"""Tableau de bord local de la chaîne : abonnés des 4 réseaux (Dossier Non Classé et Then We Zoom) et liste des vidéos.
Usage : outils/venv/bin/python tableau-de-bord/serveur.py            → http://localhost:8765
        outils/venv/bin/python tableau-de-bord/serveur.py --releve   → affiche et enregistre les chiffres du jour
        outils/venv/bin/python tableau-de-bord/serveur.py --depot DOSSIER   → copie à envoyer sur GitHub (rien d'autre du projet)
        python tableau-de-bord/serveur.py --site DOSSIER   → fabrique la page en ligne (lancé par GitHub)
Lit seulement les pages et widgets publics, sans mot de passe. S'arrête seul après 30 minutes sans visite.
"""
import datetime, glob, http.server, json, os, re, shutil, subprocess, sys, threading, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ICI = os.path.dirname(os.path.abspath(__file__)); STUDIO = os.path.dirname(ICI)
RELEVES = os.path.join(ICI, "releves.json"); PORT = 8765
POLICES = os.path.join(STUDIO, ".claude/skills/documentaireflow/assets/polices")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
PAGES = {"youtube": "https://www.youtube.com/@DossierNonClasse", "tiktok": "https://www.tiktok.com/@dossier_nonclasse",
         "instagram": "https://www.instagram.com/dossiernonclasse/", "facebook": "https://www.facebook.com/dossiernonclasse"}
TWZ = {"youtube": "https://www.youtube.com/@ThenWeZoom", "tiktok": "https://www.tiktok.com/@then.we.zoom",
       "instagram": "https://www.instagram.com/thenwezoom/", "facebook": "https://www.facebook.com/thenwezoom"}
NB = r"(\d[\d\s.,\u00a0\u202f]*(?:k|mille|m(?:illions?)?|md)?)"


def lire(url, *entetes):
    a = ["curl", "-sL", "--compressed", "-m", "20", "-H", "Accept-Language: fr"]
    for e in entetes: a += ["-H", e]
    return subprocess.run(a + [url], capture_output=True, text=True, errors="replace").stdout


def nombre(t):
    """« 1 234 » → 1234, « 1,2 k » → 1200, « 2,8 millions » → 2800000."""
    t = re.sub(r"\s", "", str(t)).lower(); m = re.fullmatch(r"([\d.,]+)(k|mille|md|m(?:illions?)?)?", t)
    if not m: raise ValueError(t)
    if not m[2]: return int(re.sub(r"\D", "", m[1]))
    return round(float(m[1].replace(",", ".")) * {"k": 1e3, "mille": 1e3, "md": 1e9}.get(m[2], 1e6))


def youtube(url):
    s = lire(url, "User-Agent: " + UA, "Cookie: SOCS=CAI")
    blocs = re.findall(r'"contentMetadataViewModel":\{"metadataRows":(.*?)"rendererContext"', s)
    b = next((x for x in blocs if '"content":"@' + url.split("@")[1].lower() + '"' in x.lower()), None)  # l'en-tête, pas une vidéo de la page
    if not b: raise ValueError("page illisible")
    etiquettes = " | ".join(re.findall(r'"accessibilityLabel":"([^"]*)"', b))
    a, v = (re.search(NB + r"\s*(?:d[’'])?\s*" + mot, etiquettes, re.I) for mot in ("abonné", "vidéo"))
    if not v or (not a and "PERSON" in b): raise ValueError("compteur introuvable")
    return {"abonnes": nombre(a[1]) if a else 0, "videos": nombre(v[1]) if v else 0}  # YouTube n'affiche rien à 0 abonné


def tiktok(url):
    s = lire(url, "User-Agent: " + UA)
    return {"abonnes": int(re.search(r'"followerCount":(\d+)', s)[1]), "videos": int(re.search(r'"videoCount":(\d+)', s)[1])}


def instagram(url):
    s = lire(url + "embed/").replace("\\", "")
    a = int(re.search(r'"followers_count":(\d+)', s)[1])
    if not a: raise ValueError("chiffre public pas encore à jour")  # Instagram montre 0 aux visiteurs pendant des heures alors qu'il y a des abonnés
    return {"abonnes": a, "videos": int(re.search(r'"posts_count":(\d+)', s)[1])}


def facebook(url):
    s = lire("https://www.facebook.com/plugins/page.php?href=" + urllib.parse.quote(url, "") + "&width=340&height=130", "User-Agent: " + UA)
    return {"abonnes": nombre(json.loads('"' + re.search(r'"followerCountFormatted":"([^"]*)"', s)[1] + '"'))}


verrou = threading.Lock(); dernier = {"t": 0, "erreurs": {}}


def releves():
    try: return json.load(open(RELEVES))
    except FileNotFoundError: return {}


def actualiser(age_max):
    """Un relevé par jour est gardé (le dernier). En cas d'échec, l'ancienne valeur reste, jamais remplacée par 0."""
    with verrou:
        r = releves()
        if time.time() - dernier["t"] < age_max: return r
        for j in r.values():
            if j.get("instagram", {}).get("abonnes") == 0: del j["instagram"]  # anciens faux 0
        noms = (youtube, tiktok, instagram, facebook)
        with ThreadPoolExecutor(8) as ex: taches = [(c, f.__name__, ex.submit(f, u[f.__name__])) for c, u in (("", PAGES), ("thenwezoom", TWZ)) for f in noms]
        jour = r.setdefault(datetime.date.today().isoformat(), {}); dernier["erreurs"] = {}
        for c, n, t in taches:  # les chiffres de Then We Zoom sont rangés à part, sous « thenwezoom »
            try: v = {**t.result(), "heure": datetime.datetime.now().strftime("%H:%M")}; (jour.setdefault(c, {}) if c else jour)[n] = v
            except Exception as e: dernier["erreurs"][c + "." + n if c else n] = f"{type(e).__name__} {e}"[:120]
        if not jour: del r[datetime.date.today().isoformat()]
        json.dump(r, open(RELEVES + ".tmp", "w"), ensure_ascii=False, indent=1); os.replace(RELEVES + ".tmp", RELEVES)
        dernier["t"] = time.time(); return r


def videos():
    v = []
    for f in sorted(glob.glob(os.path.join(STUDIO, "videos/*/fiche.json")), reverse=True):
        try: v.append({**json.load(open(f)), "image": bool(glob.glob(os.path.join(os.path.dirname(f), "*miniature.jpg")))})
        except ValueError: print("fiche illisible :", f)
    return v


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        global visite
        visite = time.time(); c = self.path.split("?")[0]
        if c in ("/", "/canaux.html", "/thenwezoom.html"): return self.envoyer("text/html; charset=utf-8", open(os.path.join(ICI, "page.html" if c == "/" else c[1:]), "rb").read())
        if c == "/donnees":
            r = actualiser(60 if "force" in self.path else 290)
            return self.envoyer("application/json", json.dumps({"releves": r, "erreurs": dernier["erreurs"], "pages": PAGES, "thenwezoom": TWZ, "videos": videos()}).encode())
        fichiers = {"/logo.png": os.path.join(STUDIO, "identite/logo.png"), "/logo-thenwezoom.png": os.path.join(STUDIO, "identite/logo-thenwezoom.png"), "/anton.ttf": os.path.join(POLICES, "Anton.ttf")}
        m = re.fullmatch(r"/miniature/(\d{3})", c)
        f = (glob.glob(os.path.join(STUDIO, f"videos/{m[1]}-*/*miniature.jpg")) or [None])[0] if m else fichiers.get(c)
        if not f: return self.send_error(404)
        self.envoyer({"jpg": "image/jpeg", "png": "image/png"}.get(f[-3:], "font/ttf"), open(f, "rb").read())

    def envoyer(self, genre, corps):
        self.send_response(200); self.send_header("Content-Type", genre); self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(corps)

    def log_message(self, *a): pass


def site(d):
    """Page fixe pour GitHub Pages : compteurs et canaux seulement, jamais le travail sur les vidéos."""
    os.makedirs(d, exist_ok=True); avant = releves(); r = actualiser(0)
    sans_heure = lambda x: {k: sans_heure(v) for k, v in x.items() if k != "heure"} if isinstance(x, dict) else x
    if sans_heure(avant) == sans_heure(r): json.dump(avant, open(RELEVES, "w"), ensure_ascii=False, indent=1)  # rien de nouveau : pas d'enregistrement inutile
    h = open(os.path.join(ICI, "page.html")).read()
    for a, b in {"fetch('/donnees'+(force?'?force':''))": "fetch('donnees.json?'+Date.now())",
                 "Le tableau de bord est arrêté. Rouvre-le avec le fichier « Ouvrir le tableau de bord ».": "Chiffres indisponibles. Réessaie dans quelques minutes.",
                 "pour chaque jour où tu ouvres cette page": "chaque jour, automatiquement"}.items():
        assert a in h, a
        h = h.replace(a, b)
    open(os.path.join(d, "index.html"), "w").write(h)
    for f in ("canaux.html", "thenwezoom.html"): shutil.copy(os.path.join(ICI, f), d)
    json.dump({"releves": r, "erreurs": dernier["erreurs"], "pages": PAGES, "thenwezoom": TWZ}, open(os.path.join(d, "donnees.json"), "w"), ensure_ascii=False)
    for f in ("logo.png", "logo-thenwezoom.png"): shutil.copy(os.path.join(STUDIO, "identite", f), d)
    shutil.copy(os.path.join(POLICES, "Anton.ttf"), os.path.join(d, "anton.ttf"))
    print("erreurs :", dernier["erreurs"])


def depot(d):
    """Seulement le tableau de bord, les logos et la police. Jamais de vidéo, miniature, script ou texte."""
    def copier(f):
        c = os.path.join(d, os.path.relpath(f, STUDIO)); os.makedirs(os.path.dirname(c), exist_ok=True); shutil.copy(f, c)
    for f in ("serveur.py", "page.html", "canaux.html", "thenwezoom.html", "releves.json"): copier(os.path.join(ICI, f))
    for f in ("Anton.ttf", "LICENCE-anton.txt"): copier(os.path.join(POLICES, f))
    for f in ("logo.png", "logo-thenwezoom.png"): copier(os.path.join(STUDIO, "identite", f))
    w = os.path.join(d, ".github/workflows"); os.makedirs(w, exist_ok=True); shutil.copy(os.path.join(ICI, "github.yml"), os.path.join(w, "github.yml"))


class Serveur(http.server.ThreadingHTTPServer):
    def server_bind(self):  # évite la recherche du nom de l'ordinateur, très lente sur Mac
        http.server.socketserver.TCPServer.server_bind(self); self.server_name, self.server_port = self.server_address


if __name__ == "__main__":
    if "--releve" in sys.argv:
        r = actualiser(0); print(json.dumps(r[max(r)], ensure_ascii=False, indent=1) if r else "aucun relevé"); print("erreurs :", dernier["erreurs"]); sys.exit()
    for o, action in (("--site", site), ("--depot", depot)):
        if o in sys.argv: action(sys.argv[sys.argv.index(o) + 1]); sys.exit()
    visite = time.time(); s = Serveur(("127.0.0.1", PORT), Page)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    while time.time() - visite < 1800: time.sleep(20)
