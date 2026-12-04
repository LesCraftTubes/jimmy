"""Quelles pages du site Aurélie affiche-t-elle après une tâche de Jimmy ? (les pages réellement touchées, pas la dernière ouverte)
Le site vient de la configuration (jamais du code) : ici un site d'exemple."""
import sys

from brain import siteurls

fails = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "ECHEC") + " " + name + ("" if cond else "  " + str(detail)))
    if not cond:
        fails.append(name)


B = "https://exemple.org"
PROFILE = {"site_url": B, "skip": ["admin/"], "rules": [["^(.*)/modeles/([\\w-]+)\\.tpl\\.php$", "/\\1/\\2/"]]}
siteurls.profile = lambda: PROFILE

check("fichier d'un contenu de page -> la page (règle par défaut _contenu)", siteurls.url_from_path("S:\\srv\\http\\doc\\_contenu\\magie.php") == B + "/doc/magie/")
check("page d'une rubrique -> sa page", siteurls.url_from_path("/srv/http/doc/glyphes/index.php") == B + "/doc/glyphes/")
check("fichier simple -> son dossier", siteurls.url_from_path("/srv/http/boutique/style.css") == B + "/boutique/")
check("règle du site (réglage) appliquée", siteurls.url_from_path("/srv/http/doc/modeles/forge.tpl.php") == B + "/doc/forge/")
check("dossier à ignorer (réglage skip)", siteurls.url_from_path("/srv/http/admin/page.php") is None)
check("sauvegarde .bak ignorée", siteurls.url_from_path("/srv/http/index.php.bak-20261120") is None)
check("session / téléversements ignorés", siteurls.url_from_path("/srv/http/uploads/a.png") is None and siteurls.url_from_path("/srv/http/sessions/x.php") is None)
check("fichier qui n'est pas du site -> rien", siteurls.url_from_path("C:\\Users\\x\\Desktop\\notes.php") is None)
check("autre racine de serveur reconnue", siteurls.url_from_path("/var/www/html/blog/index.php") == B + "/blog/")

cmd = "curl -s -o /dev/null -w '%{http_code}' https://exemple.org/doc/magie/ && ssh srv 'sed -i s/a/b/ /srv/http/doc/_contenu/glyphes.php'"
urls = siteurls.urls_from_command(cmd)
check("commande curl : l'adresse testée est trouvée", B + "/doc/magie/" in urls, urls)
check("commande ssh qui écrit : la page du fichier modifié est trouvée", B + "/doc/glyphes/" in urls, urls)
check("commande qui ne fait que lire un fichier du serveur : pas de page inventée", siteurls.urls_from_command("ssh srv 'cat /srv/http/index.php'") == [])
check("adresse d'un AUTRE site : ignorée", siteurls.urls_from_command("curl https://autre.net/x/") == [])

hints = [B + "/", B + "/doc/magie/", B + "/"]
got = siteurls.pick(hints, [], B + "/")
check("pages testées : la plus utile d'abord, l'accueil en dernier", got[0] == B + "/doc/magie/" and got[-1] == B + "/", got)
got = siteurls.pick([], ["S:\\srv\\http\\doc\\_contenu\\magie.php"], B + "/boutique/")
check("fichier modifié : sa page passe avant la page ouverte", got[0] == B + "/doc/magie/" and B + "/boutique/" not in got, got)
check("aucune info : la page ouverte, en dernier recours", siteurls.pick([], [], B + "/x/") == [B + "/x/"])
check("page vide ouverte : rien", siteurls.pick([], [], "about:blank") == [])
check("au plus 3 pages", len(siteurls.pick([B + f"/p{i}/" for i in range(9)], [], "")) == 3)
check("adresse courte pour les légendes", siteurls.short(B + "/doc/magie/") == "/doc/magie/" and siteurls.short(B) == "/")

sel = siteurls.focus_from_text('<div class="glyph-card" id="forge-zone"><h2 id="main">x</h2></div> .rune-list { color: red } https://exemple.org/doc/#gravure')
check("zone modifiée : fragment d'adresse d'abord, puis ids et classes, sans les noms génériques", sel[0] == "#gravure" and "#forge-zone" in sel and ".glyph-card" in sel and "#main" not in sel and ".rune-list" in sel, sel)
check("rien de reconnaissable -> aucune zone", siteurls.focus_from_text("x = 1") == [])

PROFILE.clear()
check("aucun site configuré : la fonction se tait (rien d'inventé)", siteurls.url_from_path("/srv/http/a/b.php") is None and siteurls.urls_from_command("curl https://exemple.org/a/") == [])

print("\nRESULTAT :", "TOUT EST OK" if not fails else f"{len(fails)} ECHEC(S) : {fails}")
sys.exit(1 if fails else 0)
