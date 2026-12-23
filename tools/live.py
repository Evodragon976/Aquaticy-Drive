import bz2, io, json, os, secrets, sys, tarfile, threading, time, urllib.parse, http.client
BASIS, TEILEN = os.environ["BASIS"], os.environ.get("TEILEN", "")
HOST = urllib.parse.urlsplit(BASIS).netloc
T0 = time.time()
def p(*a): print(f"{time.time()-T0:6.1f}s", *a, flush=True)
VORDER = ""
def roh(methode, pfad, koerper=b"", kopf=None, lesen=None):
    for versuch in range(3):
        try:
            c = http.client.HTTPSConnection(HOST, timeout=290)
            c.request(methode, pfad, body=koerper or None, headers=kopf or {})
            r = c.getresponse()
            d = r.read() if lesen is None else r.read(lesen)
            c.close()
            return r.status, r.getheaders(), d
        except (OSError, http.client.HTTPException) as e:
            if versuch == 2: raise
            time.sleep(1)
if TEILEN:
    s, h, _ = roh("GET", TEILEN[len(BASIS):])
    VORDER = "; ".join(v.split(";")[0] for k, v in h if k.lower() == "set-cookie")
class G:
    def __init__(s): s.keks = ""; s.status = 0; s.kopf = {}
    def ruf(s, m, pfad, d=None, roh_=None, lesen=None, **kopf):
        k = {"X-Drive": "1", "Cookie": "; ".join(x for x in (VORDER, s.keks) if x), **{a.replace("_", "-"): b for a, b in kopf.items()}}
        koerper = roh_ if roh_ is not None else (json.dumps(d).encode() if d is not None else b"")
        s.status, h, antwort = roh(m, pfad, koerper, k, lesen)
        s.kopf = {a.lower(): b for a, b in h}
        for a, b in h:
            if a.lower() == "set-cookie" and "__Host-drive" in b: s.keks = b.split(";")[0]
        return antwort
    def json(s, *a, **k):
        r = s.ruf(*a, **k)
        try: return json.loads(r)
        except ValueError: return {"roh": r[:200]}
    def hoch(s, name, inhalt, bild=""):
        st = s.json("POST", "/api/hochladen/start", {"name": name, "groesse": len(inhalt), "ordner": ""})
        if s.status != 200: return st
        fehler = []
        def teil(n):
            g = G(); g.keks = s.keks
            g.ruf("PUT", f"/api/hochladen/teil?n={n}", roh_=inhalt[n*st["teil"]:(n+1)*st["teil"]], X_Marke=st["marke"])
            if g.status != 200: fehler.append(g.status)
        for i in range(0, st["teile"], 3):
            ts = [threading.Thread(target=teil, args=(n,)) for n in range(i, min(i+3, st["teile"]))]
            [t.start() for t in ts]; [t.join() for t in ts]
        if fehler: return {"fehler": f"Teile: {fehler}"}
        return s.json("POST", "/api/hochladen/fertig", {"marke": st["marke"], "bild": bild})
def soll(was, ok, *mehr):
    p("ok   " if ok else "FEHLER", was, *mehr)
    if not ok: soll.fehler += 1
soll.fehler = 0
PW = "Probe " + secrets.token_urlsafe(9)
jo, kim, gast = G(), G(), G()
r = jo.json("GET", "/api/status"); soll("Status", jo.status == 200, r)
for weg in ("/pruefstoff", "/api/probe", "/umgebung", "/pruefen", "/bereit"):
    jo.ruf("GET", weg); soll("zu: " + weg, jo.status in (401, 404), jo.status)
nam = "Probe " + secrets.token_hex(3)
r = jo.json("POST", "/api/registrieren", {"name": nam, "passwort": PW}); soll("Konto", jo.status == 200, r)
if jo.status != 200: sys.exit(1)
try:
    r = kim.json("POST", "/api/registrieren", {"name": nam + " B", "passwort": PW}); soll("zweites Konto", kim.status == 200, r)
    t = time.time(); r = jo.hoch("Brief.txt", ("Das Sommerfest ist am 12. Juni 2026 auf dem Sportplatz. Der Eintritt kostet 4,50 Euro. " * 4).encode())
    soll("Text hochladen", jo.status == 200, r, f"{time.time()-t:.1f}s"); text = r.get("id")
    l = jo.json("GET", "/api/liste"); soll("ClamAV", l["dateien"][0]["schutz"].get("clamav") == "sauber", l["dateien"][0]["schutz"], "teilbar", l["dateien"][0]["teilbar"])
    if l["dateien"][0]["schutz"].get("clamav") != "sauber":
        r = jo.json("POST", "/api/pruefen", {"id": text}); p("  noch einmal:", r)
    gross = os.urandom(30_000_000)
    t = time.time(); r = jo.hoch("gross.bin", gross); soll("30 MB hochladen", jo.status == 200, r, f"{time.time()-t:.1f}s"); big = r.get("id")
    l = jo.json("GET", "/api/liste"); g = next(d for d in l["dateien"] if d["id"] == big); soll("  grosse Datei von ClamAV geprueft", g["schutz"].get("clamav") == "sauber", g["schutz"])
    t = time.time(); d = jo.ruf("GET", f"/api/datei/{big}"); soll("30 MB herunterladen", d == gross, f"{time.time()-t:.1f}s")
    d = jo.ruf("GET", f"/api/datei/{big}", Range="bytes=4194300-4194309"); soll("Bereich ueber die Grenze", jo.status == 206 and d == gross[4194300:4194310], jo.kopf.get("content-range"))
    d = jo.ruf("GET", f"/api/datei/{big}", lesen=1_000_000, Range="bytes=0-"); soll("Video abgebrochen", jo.status == 206 and d == gross[:1_000_000])
    jo.ruf("GET", f"/api/datei/{big}", Range="bytes=-0"); soll("bytes=-0", jo.status == 416)
    eicar = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE" + "!$H+H*").encode()
    r = jo.hoch("bild.bz2", bz2.compress(eicar)); soll("Virus in bz2 geloescht", jo.status == 422, r)
    puffer = io.BytesIO()
    with tarfile.open(fileobj=puffer, mode="w:xz", preset=0) as tar:
        for n, inh in (("a.bin", os.urandom(6_000_000)), ("b.com", eicar)):
            i = tarfile.TarInfo(n); i.size = len(inh); tar.addfile(i, io.BytesIO(inh))
    r = jo.hoch("archiv.tar.xz", puffer.getvalue()); soll(f"Virus in tar.xz ({len(puffer.getvalue())/1e6:.1f} MB, holt der Dienst ab)", jo.status == 422, r)
    for m in ("standard", "max"):
        r = jo.json("POST", "/api/lesen", {"id": text, "modell": m}); soll("Zusammenfassen " + m, jo.status == 200 and "Sommerfest" in json.dumps(r, ensure_ascii=False))
    t = time.time(); r = jo.json("POST", "/api/lesen", {"id": text, "modell": "max", "frage": "Was kostet der Eintritt?"}); soll("Frage", "4,50" in json.dumps(r, ensure_ascii=False), f"{time.time()-t:.2f}s")
    kim.ruf("GET", f"/api/datei/{text}"); soll("fremde Datei", kim.status == 404)
    kim.json("POST", "/api/teilen", {"tat": "neu", "ids": [text], "tage": 1, "mal": 1}); soll("fremde Datei teilen", kim.status == 404, kim.status)
    r = jo.json("POST", "/api/teilen", {"tat": "neu", "ids": [text], "tage": 1, "mal": 1, "passwort": "Sesam 77"}); soll("Link", jo.status == 200); marke = r.get("marke")
    r = gast.json("POST", "/api/geteilt", {"marke": marke}); soll("Link verlangt Passwort", r == {"passwort": True}, r)
    r = gast.json("POST", "/api/geteilt", {"marke": marke, "passwort": "falsch"}); soll("falsches Passwort", gast.status == 403)
    r = gast.json("POST", "/api/geteilt", {"marke": marke, "passwort": "Sesam 77"}); soll("richtiges Passwort", gast.status == 200 and len(r["dateien"]) == 1); aus = r.get("ausweis")
    r = gast.json("POST", "/api/geteilt/holen", {"marke": marke, "nr": 0, "ausweis": aus}); weg = r.get("weg", ""); d = gast.ruf("GET", weg); soll("Gast laedt herunter", d.startswith(b"Das Sommerfest"), gast.kopf.get("content-disposition"))
    r = gast.json("POST", "/api/geteilt/holen", {"marke": marke, "nr": 0, "ausweis": aus}); soll("Link ist aufgebraucht", gast.status == 410, r)
    st = [(gast.ruf("GET", weg), gast.status)[1] for _ in range(4)]; soll("Adresse nicht beliebig oft", st[-1] == 410, st)
    # Nebenbei nachsehen: wie schnell taucht eine Aenderung vom anderen Geraet auf?
    handy = G(); r = handy.json("POST", "/api/anmelden", {"name": nam, "passwort": PW}); soll("zweites Geraet", handy.status == 200, r)
    nr = handy.json("GET", "/api/liste")["nr"]
    for _ in range(5): r = handy.json("GET", f"/api/liste?still={nr}")
    soll("nebenbei: nichts Neues", r == {"nr": nr}, r)
    jo.hoch("neu.txt", b"hallo hallo"); t = time.time()
    while time.time() - t < 100:
        r = handy.json("GET", f"/api/liste?still={nr}")
        if "dateien" in r: break
        time.sleep(5)
    soll("neue Datei erscheint von selbst", any(d["name"] == "neu.txt" for d in r.get("dateien", [])), f"nach {time.time()-t:.0f}s")
    r = jo.json("GET", "/api/aufraeumen"); soll("Aufraeumen nur mit Geheimnis", jo.status == 401)
    jo.json("POST", "/api/abmelden", {"ueberall": True}); handy.ruf("GET", "/api/liste"); soll("ueberall abgemeldet", handy.status == 401)
    jo.json("POST", "/api/anmelden", {"name": nam, "passwort": PW}); soll("wieder angemeldet", jo.status == 200)
finally:
    for g, wie in ((jo, "erstes"), (kim, "zweites")):
        g.json("POST", "/api/konto/loeschen", {"passwort": PW}); soll(f"{wie} Konto geloescht", g.status == 200, g.status)
    jo.ruf("GET", "/api/liste"); soll("danach ist alles zu", jo.status == 401)
    p("FEHLER:", soll.fehler)
