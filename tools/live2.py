"""Kurz: Ein Konto, Ordner anlegen, bis das Verzeichnis ueber 1 KB waechst."""
import re, sys
q = open("/tmp/live.py").read()
exec(q[:q.index("PW = ")])
PW = "Probe " + secrets.token_urlsafe(9); nam = "Probe " + secrets.token_hex(3)
g = G(); g.json("POST", "/api/registrieren", {"name": nam, "passwort": PW}); p("Konto", g.status)
for n in range(14):
    r = g.json("POST", "/api/ordner", {"tat": "neu", "name": f"Ordner mit einem laengeren Namen {n}", "in": ""}); p(n, g.status, "" if g.status == 200 else r)
    l = g.json("GET", "/api/liste"); p("   Liste", g.status, l.get("nr"))
    if g.status != 200 or "fehler" in r: break
g.json("POST", "/api/konto/loeschen", {"passwort": PW}); p("geloescht", g.status)
