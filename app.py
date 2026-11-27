
from flask import Flask, render_template, request, redirect, session, url_for
import sqlite3
import os
import json
import random
import uuid
import html
import urllib.request
import urllib.parse
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")

DB = "exam.db"

ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "jarvis123")

CATEGORIES = {
    "all": None,
    "gk": 9,
    "science": 17,
    "computer": 18,
    "sports": 21,
    "geography": 22,
    "history": 23
}

def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    return db

def setup():
    db = connect()

    db.execute("""
    CREATE TABLE IF NOT EXISTS results (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT,
      score INTEGER,
      total INTEGER
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS exam_questions (
      exam_id TEXT,
      pos INTEGER,
      question_en TEXT,
      question_bn TEXT,
      options_en TEXT,
      options_bn TEXT,
      correct_index INTEGER,
      PRIMARY KEY(exam_id, pos)
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS translations (
      source TEXT PRIMARY KEY,
      translated TEXT
    )
    """)

    db.commit()
    db.close()

setup()


# English to Bengali translation with cache
def translate(text):
    text = html.unescape(text.strip())

    db = connect()
    old = db.execute(
        "SELECT translated FROM translations WHERE source=?",
        (text,)
    ).fetchone()
    db.close()

    if old:
        return old["translated"]

    try:
        params = urllib.parse.urlencode({
            "q": text,
            "langpair": "en|bn"
        })

        url = "https://api.mymemory.translated.net/get?" + params

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "JarvisExamApp/1.0"}
        )

        with urllib.request.urlopen(req, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))

        translated = data.get("responseData", {}).get(
            "translatedText", ""
        )

        translated = html.unescape(translated).strip()

        if not translated:
            return text

        db = connect()
        db.execute(
            "INSERT OR REPLACE INTO translations VALUES(?,?)",
            (text, translated)
        )
        db.commit()
        db.close()

        return translated

    except Exception:
        return text


# Fetch online questions
def fetch_questions(category="all", amount=5):

    params = {
        "amount": amount,
        "type": "multiple",
        "encode": "url3986"
    }

    cat = CATEGORIES.get(category)

    if cat:
        params["category"] = cat

    url = "https://opentdb.com/api.php?" + urllib.parse.urlencode(params)

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "JarvisExamApp/1.0"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    if data.get("response_code") != 0:
        raise Exception("Online question পাওয়া যায়নি। আবার চেষ্টা করো।")

    questions = []

    for item in data["results"]:

        question = html.unescape(
            urllib.parse.unquote(item["question"])
        )

        correct = html.unescape(
            urllib.parse.unquote(item["correct_answer"])
        )

        wrong = [
            html.unescape(urllib.parse.unquote(x))
            for x in item["incorrect_answers"]
        ]

        options = wrong + [correct]
        random.shuffle(options)

        correct_index = options.index(correct)

        # Translate question and four options
        question_bn = translate(question)
        options_bn = [translate(x) for x in options]

        questions.append({
            "question_en": question,
            "question_bn": question_bn,
            "options_en": options,
            "options_bn": options_bn,
            "correct_index": correct_index
        })

    return questions


@app.route("/")
def home():
    return render_template(
        "index.html",
        error=request.args.get("error", "")
    )


# Start exam
@app.route("/exam", methods=["POST"])
def exam():

    name = request.form.get("name", "").strip()
    lang = request.form.get("lang", "bn")
    category = request.form.get("category", "all")

    if not name:
        return redirect("/")

    if category not in CATEGORIES:
        category = "all"

    if lang not in ("bn", "en"):
        lang = "bn"

    try:
        questions = fetch_questions(category, 5)

        if not questions:
            return redirect("/?error=No questions found")

        exam_id = str(uuid.uuid4())

        db = connect()

        for i, q in enumerate(questions):
            db.execute("""
            INSERT INTO exam_questions
            VALUES(?,?,?,?,?,?,?)
            """, (
                exam_id,
                i,
                q["question_en"],
                q["question_bn"],
                json.dumps(q["options_en"], ensure_ascii=False),
                json.dumps(q["options_bn"], ensure_ascii=False),
                q["correct_index"]
            ))

        db.commit()
        db.close()

        session["exam_id"] = exam_id
        session["name"] = name[:50]
        session["lang"] = lang

        display_questions = []

        for i, q in enumerate(questions):
            display_questions.append({
                "number": i,
                "question": q["question_bn"] if lang == "bn" else q["question_en"],
                "options": q["options_bn"] if lang == "bn" else q["options_en"]
            })

        return render_template(
            "exam.html",
            questions=display_questions
        )

    except Exception as e:
        print("Question API error:", e)
        return redirect("/?error=Question service is temporarily unavailable")


# Submit exam
@app.route("/submit", methods=["POST"])
def submit():

    exam_id = session.get("exam_id")
    name = session.get("name")

    if not exam_id or not name:
        return redirect("/")

    db = connect()

    questions = db.execute(
        "SELECT * FROM exam_questions WHERE exam_id=? ORDER BY pos",
        (exam_id,)
    ).fetchall()

    if not questions:
        db.close()
        return redirect("/")

    score = 0

    for q in questions:
        selected = request.form.get("q" + str(q["pos"]))

        try:
            if selected is not None and int(selected) == q["correct_index"]:
                score += 1
        except ValueError:
            pass

    db.execute(
        "INSERT INTO results(name,score,total) VALUES(?,?,?)",
        (name, score, len(questions))
    )

    db.execute(
        "DELETE FROM exam_questions WHERE exam_id=?",
        (exam_id,)
    )

    db.commit()
    db.close()

    session.pop("exam_id", None)
    session.pop("name", None)

    return render_template(
        "result.html",
        score=score,
        total=len(questions),
        name=name
    )


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect("/login")
        return f(*args, **kwargs)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():

    error = ""

    if request.method == "POST":

        if (
            request.form.get("username") == ADMIN_USER
            and request.form.get("password") == ADMIN_PASS
        ):
            session["admin"] = True
            return redirect("/admin")

        error = "Wrong Username or Password!"

    return render_template("login.html", error=error)


@app.route("/admin")
@admin_required
def admin():

    db = connect()

    results = db.execute(
        "SELECT * FROM results ORDER BY id DESC"
    ).fetchall()

    total_questions = db.execute(
        "SELECT COUNT(*) FROM translations"
    ).fetchone()[0]

    db.close()

    return render_template(
        "admin.html",
        results=results,
        total_questions=total_questions
    )


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=9001)

