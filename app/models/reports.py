"""Aggregate local calendar periods from saved attempts, never from a browser clock."""
from datetime import date, timedelta


def analysis(repo, user_id, period, today=None):
    today = today or date.today()
    if period == "month":
        index = today.year * 12 + today.month - 1
        starts = [date(m // 12, m % 12 + 1, 1) for m in range(index - 11, index + 1)]
    elif period == "week":
        monday = today - timedelta(days=today.weekday())
        starts = [monday - timedelta(weeks=i) for i in reversed(range(8))]
    else:
        starts = [today - timedelta(days=i) for i in reversed(range(7))]
    with repo.connect() as db:
        days = db.execute("""SELECT date(r.completed_at,'localtime') day, count(*) attempts,
            sum(valid) reps, count(r.score) rated, sum(CASE WHEN valid AND r.score>=80 THEN 1 ELSE 0 END) good
            FROM repetitions r JOIN training_runs t ON t.id=r.run_id
            WHERE t.user_id=? GROUP BY day ORDER BY day""", (user_id,)).fetchall()
        exercises = db.execute("""WITH sets AS (
            SELECT r.exercise,r.run_id,sum(valid) n,count(*) attempts,
                   max(CASE WHEN valid THEN r.score END) top_score
            FROM repetitions r JOIN training_runs t ON t.id=r.run_id WHERE t.user_id=?
            GROUP BY r.run_id,r.exercise)
            SELECT exercise,sum(n) reps,sum(attempts) attempts,max(n) best_set,max(top_score) best
            FROM sets GROUP BY exercise ORDER BY reps DESC""", (user_id,)).fetchall()
        goals = db.execute("""WITH done AS (
            SELECT date(completed_at,'localtime') day,exercise,count(*) n
            FROM repetitions r JOIN training_runs t ON t.id=r.run_id
            WHERE t.user_id=? AND r.valid GROUP BY day,exercise)
            SELECT g.*,coalesce(done.n,0) done FROM personal_goals g LEFT JOIN done USING(day,exercise)
            WHERE user_id=? AND day<=? ORDER BY day DESC,exercise""",
            (user_id, user_id, today.isoformat())).fetchall()
        errors = db.execute("""SELECT text,count(*) n FROM feedback_events f JOIN training_runs t
            ON t.id=f.run_id WHERE t.user_id=? GROUP BY text ORDER BY n DESC,text LIMIT 10""",
            (user_id,)).fetchall()
    active = set()
    buckets = {start:0 for start in starts}
    for row in days:
        day = date.fromisoformat(row["day"])
        if row["reps"]:
            active.add(day)
        if period == "month":
            day = day.replace(day=1)
        elif period == "week":
            day -= timedelta(days=day.weekday())
        if day in buckets:
            buckets[day] += row["reps"]
    streak = 0
    cursor = today if today in active else today - timedelta(days=1)
    while cursor in active:
        streak += 1
        cursor -= timedelta(days=1)
    rated = sum(d["rated"] for d in days)
    achieved = sum(g["done"] >= g["target"] for g in goals)
    return dict(period=period, buckets=buckets, maximum=max(1, *buckets.values()),
                streak=streak, active_days=len(active), attempts=sum(d["attempts"] for d in days),
                reps=sum(d["reps"] for d in days), exercises={e["exercise"]:e for e in exercises},
                form_rate=round(100 * sum(d["good"] for d in days) / rated, 1) if rated else None,
                goals=goals, achieved=achieved, goal_rate=round(100 * achieved / len(goals), 1) if goals else None,
                errors=errors)


def all_runs(db, uid=None, before=0, limit=50):
    return db.execute("""SELECT t.id,t.status,t.started_at,t.ended_at,t.score,t.user_id,u.username,
        count(r.id) attempts,coalesce(sum(r.valid),0) reps FROM training_runs t
        LEFT JOIN users u ON u.id=t.user_id LEFT JOIN repetitions r ON r.run_id=t.id
        WHERE (? IS NULL OR t.user_id=? OR (?=0 AND t.user_id IS NULL))
        AND (?=0 OR t.id<?) GROUP BY t.id ORDER BY t.id DESC LIMIT ?""",
        (uid, uid, uid, before, before, limit)).fetchall()
