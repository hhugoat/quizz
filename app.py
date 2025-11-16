import os
import json
from flask import Flask, render_template, redirect, url_for, request
from flask_socketio import SocketIO, emit

app = Flask(__name__)
app.config["SECRET_KEY"] = "dev-secret"
socketio = SocketIO(app)

QUIZ_FILE = "quiz.json"


def load_quiz():
    if os.path.exists(QUIZ_FILE):
        with open(QUIZ_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    # Quiz par défaut si le fichier n'existe pas encore
    return [
        {
            "id": 0,
            "question": "Quelle est la capitale de la France ?",
            "choices": ["Paris", "Lyon", "Marseille", "Bordeaux"],
            "answer": 0
        },
        {
            "id": 1,
            "question": "Combien vaut 2 + 2 ?",
            "choices": ["3", "4", "5", "22"],
            "answer": 1
        }
    ]


def save_quiz(quiz):
    with open(QUIZ_FILE, "w", encoding="utf-8") as f:
        json.dump(quiz, f, ensure_ascii=False, indent=2)


quiz = load_quiz()
current = {
    "index": 0,
    "answered": set(),
    "answers": {}  # choice_index -> [noms de joueurs]
}



# --------- GESTION DES JOUEURS ---------
# players = { sid: {"name": "Hugo", "score": 3} }
players = {}

# --------- GESTION DES ADMINS (maître de jeu) ---------
admins = set()


def get_next_id():
    if not quiz:
        return 0
    return max(q["id"] for q in quiz) + 1


@app.route("/")
def index():
    return redirect(url_for("player"))


@app.route("/screen")
def screen():
    return render_template("screen.html")


@app.route("/player")
def player():
    return render_template("player.html")


@app.route("/host")
def host():
    return render_template("host.html")


# --------- PAGE ADMIN ---------
@app.route("/admin", methods=["GET", "POST"])
def admin():
    global quiz

    # Ajout d'une nouvelle question
    if request.method == "POST":
        action = request.form.get("action")

        if action == "add":
            question = request.form.get("question", "").strip()
            choices = [
                request.form.get("choice1", "").strip(),
                request.form.get("choice2", "").strip(),
                request.form.get("choice3", "").strip(),
                request.form.get("choice4", "").strip(),
            ]
            choices = [c for c in choices if c]

            answer_index = int(request.form.get("answer", "0"))

            if question and choices and 0 <= answer_index < len(choices):
                new_q = {
                    "id": get_next_id(),
                    "question": question,
                    "choices": choices,
                    "answer": answer_index
                }
                quiz.append(new_q)
                save_quiz(quiz)

    return render_template("admin.html", quiz=quiz)


@app.route("/admin/edit/<int:q_id>", methods=["GET", "POST"])
def admin_edit(q_id):
    global quiz
    q = next((x for x in quiz if x["id"] == q_id), None)
    if not q:
        return "Question introuvable", 404

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        choices = [
            request.form.get("choice1", "").strip(),
            request.form.get("choice2", "").strip(),
            request.form.get("choice3", "").strip(),
            request.form.get("choice4", "").strip(),
        ]
        choices = [c for c in choices if c]
        answer_index = int(request.form.get("answer", "0"))

        if question and choices and 0 <= answer_index < len(choices):
            q["question"] = question
            q["choices"] = choices
            q["answer"] = answer_index
            save_quiz(quiz)
            return redirect(url_for("admin"))

    choices_filled = q["choices"] + [""] * (4 - len(q["choices"]))
    return render_template(
        "admin_edit.html",
        q=q,
        choices_filled=choices_filled
    )


@app.route("/admin/delete/<int:q_id>", methods=["POST"])
def admin_delete(q_id):
    global quiz
    quiz = [x for x in quiz if x["id"] != q_id]
    save_quiz(quiz)
    return redirect(url_for("admin"))


# --------- SOCKET.IO / JOUEURS & SCORES ---------

@socketio.on("register_player")
def handle_register_player(data):
    """
    Un joueur se connecte et envoie son pseudo.
    """
    name = data.get("name", "").strip() or "Joueur"
    sid = request.sid

    # Si le pseudo existe déjà, on peut laisser comme ça,
    # ou ajouter quelque chose, mais on va rester simple.
    players[sid] = {"name": name, "score": 0}

    # On renvoie le scoreboard à tout le monde
    emit("scoreboard", list(players.values()), broadcast=True)


@socketio.on("disconnect")
def handle_disconnect():
    """
    Quand un client se déconnecte, on le retire des joueurs et des admins si besoin.
    """
    sid = request.sid

    # Si c'était un joueur
    if sid in players:
        del players[sid]
        emit("scoreboard", list(players.values()), broadcast=True)

    # Si c'était un admin
    if sid in admins:
        admins.discard(sid)


# --------- SOCKET.IO / QUIZ ---------

@socketio.on("register_admin")
def handle_register_admin():
    """
    Un client (par ex. /screen) se déclare comme administrateur de la partie.
    """
    sid = request.sid
    admins.add(sid)


@socketio.on("get_question")
def handle_get_question():
    if not  quiz:
        emit("question_data", {
            "id": -1,
            "question": "Aucune question disponible. Ajoute des questions dans /admin.",
            "choices": [],
            "answer": 0
        })
        return

    # Index actuel
    idx = current.get("index", 0)
    if idx >= len(quiz):
        idx = 0
        current["index"] = 0

    q = quiz[idx]
    emit("question_data", q)

    # ⚡️ prévisualisation de la prochaine question
    next_index = (idx + 1) % len(quiz)
    next_q = quiz[next_index] if quiz else None
    emit("next_question_preview", {
        "question": next_q["question"] if next_q else None
    })

    # Stats de réponses actuelles
    total_players = len(players)
    answered_count = len(current.get("answered", set()))
    remaining = max(0, total_players - answered_count)

    # Scoreboard & répartition
    emit("scoreboard", list(players.values()))
    emit("answers_update", {
        "answers": current.get("answers", {}),
        "total_players": total_players,
        "answered_count": answered_count,
        "remaining": remaining,
    })





@socketio.on("next_question")
def handle_next_question():
    if not quiz:
        return

    sid = request.sid

    # 🔒 Seuls les admins (host, screen si tu veux) peuvent passer à la question suivante
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    # On avance l'index
    idx = current.get("index", 0)
    idx = (idx + 1) % len(quiz)
    current["index"] = idx

    # On reset les réponses pour cette nouvelle question
    current["answered"] = set()
    current["answers"] = {}

    q = quiz[idx]
    emit("question_data", q, broadcast=True)

        # ⚡️ prévisualisation de la prochaine question
    next_index = (idx + 1) % len(quiz)
    next_q = quiz[next_index] if quiz else None
    emit("next_question_preview", {
        "question": next_q["question"] if next_q else None
    }, broadcast=True)

    # Stats : nouvelle question → personne n’a répondu
    total_players = len(players)
    answered_count = 0
    remaining = total_players

    emit("answers_update", {
        "answers": current["answers"],
        "total_players": total_players,
        "answered_count": answered_count,
        "remaining": remaining,
    }, broadcast=True)

@socketio.on("start_timer")
def handle_start_timer(data):
    """
    Le host démarre un minuteur pour la question en cours
    ET révèle les réponses aux joueurs.
    """
    sid = request.sid
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    duration = int(data.get("duration", 10))
    if duration < 1:
        duration = 1

    # 1 Démarrer le minuteur sur tous les écrans
    emit("timer_start", {"duration": duration}, broadcast=True)

    # 2  Révéler les réponses aux joueurs
    emit("answers_reveal", broadcast=True)



@socketio.on("stop_timer")
def handle_stop_timer():
    """
    Le host arrête le minuteur en cours.
    """
    sid = request.sid
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    emit("timer_stop", broadcast=True)

@socketio.on("show_names_on_screen")
def handle_show_names_on_screen():
    """
    Le host décide d'afficher les noms des joueurs sous leurs réponses sur l'écran.
    """
    sid = request.sid
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    emit("show_answer_names_on_screen", broadcast=True)


@socketio.on("reveal_answers")
def handle_reveal_answers():
    """
    Le host décide d'afficher les réponses sur les téléphones.
    """
    sid = request.sid
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    # On informe tous les clients (surtout /player) que les réponses peuvent s'afficher
    emit("answers_reveal", broadcast=True)


@socketio.on("reset_scores")
def handle_reset_scores():
    """
    Remet tous les scores à 0. Réservé aux admins (host).
    """
    sid = request.sid

    # Seuls les admins peuvent reset
    if sid not in admins:
        emit("not_authorized", {"reason": "not_admin"}, to=sid)
        return

    for p in players.values():
        p["score"] = 0

    # On renvoie le scoreboard à tout le monde
    emit("scoreboard", list(players.values()), broadcast=True)



@socketio.on("answer")
def handle_answer(data):
    if not quiz:
        return

    if "answered" not in current:
        current["answered"] = set()
    if "answers" not in current:
        current["answers"] = {}

    sid = request.sid

    # 🔒 Si ce joueur a déjà répondu à cette question, on ignore
    if sid in current["answered"]:
        emit("answer_rejected", {"reason": "already_answered"}, to=sid)
        return

    # On marque ce joueur comme ayant répondu pour cette question
    current["answered"].add(sid)

    choice_index = data.get("choice")
    idx = current["index"]
    if idx >= len(quiz):
        return

    q = quiz[idx]
    correct = (choice_index == q["answer"])

    player = players.get(sid)
    if player and correct:
        player["score"] += 1

   
    # 📝 On ajoute le joueur dans la liste des joueurs ayant choisi cette réponse
    if player:
        answers = current["answers"]
        answers.setdefault(choice_index, [])
        if player["name"] not in answers[choice_index]:
            answers[choice_index].append(player["name"])

    # Calcul des stats de réponses
    total_players = len(players)
    answered_count = len(current["answered"])
    remaining = max(0, total_players - answered_count)

    result = {
        "correct": correct,
        "choice": choice_index,
        "correct_index": q["answer"],
        "player_name": player["name"] if player else "Inconnu",
        "player_score": player["score"] if player else None,
    }

    # Message global pour écran/host
    emit("answer_result_screen", result, broadcast=True)
    # Message privé pour le joueur
    emit("answer_result_player", result, to=sid)
    # Mise à jour de la répartition des réponses + stats pour le host
    emit("answers_update", {
        "answers": current["answers"],
        "total_players": total_players,
        "answered_count": answered_count,
        "remaining": remaining,
    }, broadcast=True)
    # Scoreboard pour tout le monde
    emit("scoreboard", list(players.values()), broadcast=True)






if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000)
