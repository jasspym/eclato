"""Ajoute les réactions des jours écoulés aux totaux de reactions.json.

    python scripts/aggregate.py data/reactions.json

Lit l'événement `reaction_final` par l'API de rapports de Google Analytics, un jour à la fois : `through` garde le
dernier jour compté, donc relancer le script ne compte jamais un vote deux fois.
"""

import datetime as dt
import json
import os
import re
import sys

KEYS = {"rire": "r", "pleurs": "p", "colere": "c", "choc": "ch", "gene": "g"}
STORY_ID = re.compile(r"^(fr|en|es|pt|it|de)-[a-z_]+-\d{3,4}$")

# Google Analytics complète une journée pendant 48 h environ.
SETTLE_DAYS = 3
PAGE = 100_000


def day_rows(call, day):
    """(histoire, réaction, nombre) d'un jour. `call(corps)` rend la réponse JSON de runReport."""
    offset, rows = 0, []
    while True:
        report = call({
            "dateRanges": [{"startDate": str(day), "endDate": str(day)}],
            "dimensions": [{"name": "customEvent:story_id"}, {"name": "customEvent:reaction"}],
            "metrics": [{"name": "eventCount"}],
            "dimensionFilter": {"filter": {"fieldName": "eventName", "stringFilter": {"value": "reaction_final"}}},
            "orderBys": [{"dimension": {"dimensionName": "customEvent:story_id"}},
                         {"dimension": {"dimensionName": "customEvent:reaction"}}],
            "limit": PAGE,
            "offset": offset,
        })
        page = report.get("rows", [])
        for row in page:
            story, reaction = (d["value"] for d in row["dimensionValues"])
            rows.append((story, reaction, int(row["metricValues"][0]["value"])))
        if report.get("metadata", {}).get("dataLossFromOtherRow"):
            print(f"::warning::{day} : Google a regroupé des histoires dans « (other) », votes non comptés")
        offset += PAGE
        if offset >= report.get("rowCount", 0) or not page:
            return rows


def add(stories, rows):
    """Ajoute des lignes aux totaux. Rend le nombre de votes ignorés (« (other) », « (not set) »)."""
    ignored = 0
    for story, reaction, count in rows:
        key = KEYS.get(reaction)
        if key is None or not STORY_ID.match(story) or count < 0:
            ignored += count
            continue
        counts = stories.setdefault(story, dict.fromkeys([*KEYS.values(), "n"], 0))
        counts[key] += count
        counts["n"] += count
    return ignored


def update(data, call, today, start):
    """Compte chaque jour complet pas encore compté. Un échec garde les jours déjà ajoutés."""
    day = dt.date.fromisoformat(data["through"]) + dt.timedelta(days=1) if "through" in data else start
    error = None
    while day <= today - dt.timedelta(days=SETTLE_DAYS):
        try:
            rows = day_rows(call, day)
        except Exception as failure:  # le jour entier sera repris au prochain passage
            error = failure
            break
        ignored = add(data["stories"], rows)
        print(f"{day} : {sum(r[2] for r in rows) - ignored} votes, {ignored} ignorés")
        data["through"] = str(day)
        day += dt.timedelta(days=1)
    return error


def write(path, data, now):
    ordered = {"version": 1, "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    if "through" in data:
        ordered["through"] = data["through"]
    ordered["stories"] = dict(sorted(data["stories"].items()))
    with open(path, "w", encoding="utf-8") as file:
        json.dump(ordered, file, separators=(",", ":"))
        file.write("\n")


def google_call():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    credentials = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GA_SERVICE_ACCOUNT"]),
        scopes=["https://www.googleapis.com/auth/analytics.readonly"])
    session = AuthorizedSession(credentials)
    url = f"https://analyticsdata.googleapis.com/v1beta/properties/{os.environ['GA_PROPERTY_ID']}:runReport"

    def call(body):
        response = session.post(url, json=body, timeout=60)
        response.raise_for_status()
        return response.json()

    return call


def main(path):
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    before = data.get("through")
    now = dt.datetime.now(dt.timezone.utc)
    error = update(data, google_call(), now.date(), dt.date.fromisoformat(os.environ["GA_START_DATE"]))
    if data.get("through") != before:
        write(path, data, now)
    if error:
        # L'étape suivante publie quand même les jours réussis.
        print(f"::warning::arrêt après {data.get('through')} : {error}")
        if data.get("through") == before:
            sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1])
