<!--
Was ist neu: die Release-Notizen aller Versionen, die neueste oben. Die App zeigt sie unter /neu,
der Release nimmt seine Notizen von hier (`tischlein notizen X.Y.Z`, siehe docs/betrieb.md).
Je Version „# X.Y.Z · TT.MM.JJJJ“, darunter „## Neu“ und „## Geändert“, je Punkt ein fettes
Stichwort und ein Satz für die Familie.
-->

# 0.20.0 · 01.01.2027

## Neu
- **Kuchen suchen:** Unter „Neues finden“ schaltet ihr zwischen Gerichten und Kuchen um, bei allen vier Quellen. Übernommene Kuchen bekommen in Paprika die Kategorie „Kuchen“ und bleiben aus dem Wochenplan draußen.

# 0.19.0 · 01.01.2027

## Neu
- **Stöbern bei Food with Love:** vierte Quelle, nur Hauptgerichte und Beilagen. Übernommene Rezepte bringen Zutaten, Thermomix-Schritte und Foto mit, die Tipps landen als Notiz in Paprika. Sterne gibt es dort nicht.

# 0.18.1 · 30.12.2026

## Geändert
- **Gab’s nicht:** Ein Nachtrag bleibt stehen, „Gab’s nicht“ gilt nur für das geplante Gericht. Bis „Doch gekocht“ lässt sich der Tag nicht bewerten oder umplanen, und „Doch gekocht“ bringt auch den Reste-Tag zurück.
- **Rezept wählen:** Was schon gegessen ist, bleibt im Plan stehen, auch wenn ihr dasselbe Gericht später in der Woche noch einmal wählt.
- **Bewerten:** Eine Bewertung zählt nur für das Gericht, das an dem Tag auf dem Tisch stand. Eine veraltete Seite auf einem zweiten Handy bewertet nichts Falsches mehr. Nach einer Bewertung gibt es für die Änderung davor kein „Rückgängig“ mehr.
- **Allergien:** Tischlein erkennt mehr Zutaten (zum Beispiel Haferflocken und Bier bei Gluten) und versteht auch „Fische“, „Laktoseintoleranz“ oder „Zöliakie“. Den Blick aufs Rezept und auf die Packung ersetzt das weiterhin nicht.
- **Abneigungen und Muss weg:** „Lauch“ meint nicht mehr Knoblauch, „Reis“ nicht mehr Kartoffelbrei.
- **Einkaufsliste:** Mengen wie „1 1/2 EL“, „1.000 g“, „ca. 500 g“ und „2 x 400 g“ stimmen. Abgehaktes bleibt abgehakt, wenn das Handy die Liste ohne Netz neu lädt.
- **Erinnerung am Abend:** Sie kommt auch, wenn ihr die Woche erst später am Abend freigebt oder Home Assistant kurz nicht erreichbar war.
- **Paprika:** Antwortet Paprika mit etwas Unlesbarem, behält Tischlein seine Rezepte und meldet die Störung.

# 0.18.0 · 29.12.2026

## Neu
- **Gab’s nicht:** Fiel ein geplantes Essen aus, tippt ihr neben den Bewertungen auf „Gab’s nicht“. Das Gericht zählt dann nicht als gekocht, und ein Reste-Tag danach wird neu geplant. „Doch gekocht“ nimmt es zurück.

## Geändert
- **Rückblick:** Gerichte ohne Bewertung tragen den Hinweis „nicht bestätigt“. Bestätigen müsst ihr nichts, in freigegebenen Wochen zählen sie weiter als gekocht.
- **Nicht freigegebene Wochen:** Tischlein fragt auch dort „Wie war …?“. Was ihr bewertet oder nachtragt, zählt als gekocht und steht im Rückblick; Bewertetes bleibt beim Neuplanen stehen.

# 0.17.0 · 29.12.2026

## Neu
- **Familie:** In den Einstellungen tragt ihr Kinder ein und zu jeder Person, was sie nicht mag oder nicht verträgt.
- **Allergien:** Gerichte, in deren Namen oder Zutaten Tischlein eine eingetragene Allergie erkennt, plant es nie von selbst. Wählt ihr so ein Gericht von Hand, steht ein Hinweis dabei. Den Blick aufs Rezept und auf die Packung ersetzt das nicht.
- **Einzeln bewerten:** Jede Person kann ihr eigenes Urteil abgeben. Bewerten könnt ihr jetzt auch beim Kochen und im Rückblick.
- **Muss weg:** Tragt unter der Woche ein, was im Kühlschrank liegt. Die nächste Planung bevorzugt Gerichte damit, nach zwei Wochen verschwindet der Eintrag von selbst.
- **Vorbereitung:** Tischlein weiß, wie viele Tage vorher etwas auftauen oder einweichen muss, und erinnert morgens daran. Erledigtes hakt ihr ab, auf Wunsch steht es als eigener Termin im Kalender.
- **Wochenschema:** Thementage, Portionen, Vorräte und die Zeiten der Meldungen lassen sich in den Einstellungen ändern.
- **So funktioniert’s:** Eine Hilfeseite erklärt Tischlein kurz. Ihr findet sie in den Einstellungen.
- **Paprika-Wochenplan (Versuch):** Freigegebene Wochen lassen sich auf Knopfdruck in den Wochenplan von Paprika schreiben. Das ist noch nicht mit einem echten Konto erprobt und deshalb ausgeschaltet; einschalten könnt ihr es in den Einstellungen.

## Geändert
- **Bewertungen:** Die Knöpfe heißen überall gleich: „Gut“, „Ging so“, „Kam nicht an“ und „Nie wieder“.
- **Kinder-OK:** Sobald ein Kind eingetragen ist, macht ein „Gut“ von Erwachsenen ein Gericht nicht mehr zu Kinder-OK. Es zählt das Urteil der Kinder oder eines ohne Namen.
- **Reste-Tag:** Tragt ihr ein anderes Gericht nach, plant Tischlein auch den Reste-Tag danach neu.
- **Begründungen:** An den Gerichten steht, warum sie dran sind, etwa „Kam gut an, zuletzt vor 2 Wochen“, und welche angebrochene Packung sie mit einem anderen Gericht teilen.
- **Ohne Netz:** Die zuletzt geöffneten Gerichte gehen auch offline auf. Für alles andere erklärt eine Seite, was gerade nicht geht.
- **Störungen:** Klappt der Abgleich mit Paprika oder der Wochenentwurf dreimal hintereinander nicht, meldet Tischlein das an Home Assistant.

# 0.16.2 · 29.12.2026

## Geändert
- **Unter der Haube:** Tischlein läuft auf einer neueren Version seines Webservers. Für euch ändert sich nichts, alles funktioniert wie bisher.

# 0.16.1 · 21.12.2026

## Geändert
- **Unter der Haube:** Tischlein läuft auf neueren Versionen seiner Bausteine (Webserver, Python-Bibliotheken). Für euch ändert sich nichts, alles funktioniert wie bisher.

# 0.16.0 · 12.12.2026

## Neu
- **Neue Version:** Kommt eine neue Version auf den Server, bietet Tischlein unten an, die Seite neu zu laden. Danach zeigt es einmal, auf welcher Version ihr jetzt seid.
- **Was ist neu:** Was sich mit jeder Version geändert hat, steht jetzt in der App. Ihr findet es über die Versionsnummer in der Seitenleiste und ganz unten in den Einstellungen.

# 0.15.1 · 12.12.2026

## Geändert
- **Einkaufsliste:** Bei Gerichten mit Komma im Namen, etwa „Spinat, Spiegelei und Salzkartoffeln“, steht neben der Zutat wieder der Kochtag statt des ganzen Gerichtsnamens, und der Name der Zutat bleibt lesbar.

# 0.15.0 · 09.12.2026

## Neu
- **Thema Vegetarisch:** Ein Thema ohne festen Tag für Gerichte ohne Fleisch und Fisch, die zu keinem Thementag passen, etwa Gratin oder Ofengemüse. Über „Thema diese Woche“ lässt es sich für einen Tag wählen.
- **Vorschläge kommen von selbst:** Bringt der Paprika-Abgleich neue Rezepte, schlägt Tischlein dafür Thema und Kochzeit vor und meldet es über Home Assistant. An „Rezepte“ in der Leiste steht, wie viele Vorschläge noch zu prüfen sind.

## Geändert
- **Anderes Gericht:** Der Knopf springt nicht mehr zwischen zwei, drei Gerichten hin und her. Er zeigt nacheinander alle Gerichte zum Thema, zuerst die Kinder-OK-Gerichte. Ist alles durch, verweist die Tageskarte auf „Rezept wählen“ und den Themenwechsel.
- **Themenvorschläge:** Passen mehrere Themen, gilt der Thementag, ein Linsengericht bleibt also bei Hülsenfrüchte. Rezepte, zu denen bisher kein Thema passte, werden noch einmal gefragt.
- **Bring:** Mengen, die nur ähnlich aussehen, und zwei Schreibweisen desselben Artikels kommen richtig an. Was während einer Übergabe geändert wird, geht nicht mehr verloren.
- **Meldungen:** Eine Home-Assistant-Adresse ohne `http://` gilt als nicht erreichbar, statt Erinnerungen und Bring-Übergaben scheitern zu lassen.

# 0.14.0 · 20.11.2026

## Neu
- **An Bring übergeben:** Unter dem Eingabefeld der Einkaufsliste schickt ein Knopf die offenen Einträge nach Bring. Eingekauft wird in Bring, Tischlein stellt die Liste nur zusammen.
- **Bring aktualisieren:** Ändert sich die Liste nach der Übergabe (umgeplant, neu gesammelt, abgehakt, gelöscht), steht dort, was neu ist, welche Menge sich geändert hat und was wegfällt. Ein Klick schickt nur diesen Unterschied, und Weggefallenes verschwindet aus Bring.

## Geändert
- **Kein Abgleich mehr im Hintergrund:** Tischlein schickt nichts mehr von selbst nach Bring und liest Bring nicht mehr zurück. Damit tauchen beim Neu-Sammeln keine Einträge mehr als „von Bring abgehakt“ oder „Aus Bring“ auf.
- **Haken in Tischlein** heißt jetzt „brauchen wir nicht“: Abgehaktes geht nicht nach Bring und wird beim nächsten Aktualisieren dort entfernt.
- **Einstellungen:** Unter Bring wählt ihr nur noch die Liste; „Automatisch abgleichen“ gibt es nicht mehr.

# 0.13.5 · 19.11.2026

## Geändert
- **Aktualisieren und Bring:** Was beim Neu-Sammeln der Einkaufsliste wegfällt oder anders heißt, taucht nicht mehr fälschlich unter „Aus Bring“ wieder auf. Dort landet nur noch, was wirklich jemand in Bring eingetragen hat.

# 0.13.4 · 19.11.2026

## Geändert
- **Ein Feld zum Hinzufügen:** „500 g Hack“ so eintippen, wie man es sagt, und auf + tippen; Tischlein trennt die Menge selbst ab.
- **Menge zuerst:** Die Liste liest sich wie ein Einkaufszettel („250 g Halloumi“); statt langer Gerichtnamen stehen rechts nur die Tage („Mo · Mi“).
- **Aktualisieren:** Neu aus dem Wochenplan sammeln steht jetzt sichtbar im Kopf der Liste statt im Menü.

# 0.13.3 · 19.11.2026

## Geändert
- **Einkaufsliste mit LLM klappt wieder:** Bei vollen Wochen wurde die Antwort des Modells mitten im JSON abgeschnitten („kein gültiges JSON“). Tischlein lässt dem Modell jetzt genug Platz und nennt die Gerichte nur noch mit Nummern, das hält die Antwort kurz.
- **Neues finden aufgeräumt:** Die LLM-Ideen sind raus. Ein Rezept-Link kommt jetzt einfach ins Suchfeld und öffnet direkt die Vorschau; darunter stehen Vorrat pro Thema und Zum Ausprobieren.

# 0.13.2 · 19.11.2026

## Geändert
- **Weniger Text auf dem Handy:** Erklärsätze, die nur beim ersten Mal helfen, stehen nur noch am Rechner; Doppeltes ist auf allen Seiten gestrichen.
- **Symbole:** „Mit Paprika abgleichen“ ist auf dem Handy ein Knopf mit Kreispfeilen, „Nicht interessant“ bei den Ideen ein ✕.
- **Rezept wählen:** Zwischenüberschriften „Passt zum Thema“ und „Andere Gerichte“ statt eines Hinweises unter jeder Zeile.
- **Tastatur:** Die untere Leiste verschwindet, solange ein Eingabefeld aktiv ist, und schiebt sich beim Scrollen nicht mehr über die Tastatur.

# 0.13.1 · 19.11.2026

## Geändert
- **Kein Ziehen mehr:** Der Griff zum Verschieben per Ziehen ist weg, weil Tage dabei aus Versehen getauscht wurden. Verschieben geht über „Mehr“ → „Verschieben auf“.
- **Erst entscheiden, dann Portionen:** In jeder Tageszeile stehen „Anderes Gericht“, „Kein Mittagessen“ und „Mehr“ vorn, die Portionen rechts.
- **Freigeben nach dem letzten Tag:** Unter der Woche stehen jetzt „Woche freigeben“ und die Einkaufsliste vorn; Rückblick und „Woche neu planen“ sitzen etwas abseits.

# 0.13.0 · 19.11.2026

## Neu
- **Schnell tauschen:** Neben „Mehr“ steht an jedem Tag ein Symbol für ein anderes Gericht und eins für „Kein Mittagessen“ mit Auswahl des Grunds.
- **Tag beim Übernehmen wählen:** Ein neues Rezept lässt sich beim Übernehmen nach Paprika direkt auf einen Tag der nächsten Woche legen; gibt es noch keinen Plan, entsteht der Entwurf mit.
- **Fortschritt beim Übernehmen:** Jeder Schritt (Rezept lesen, Foto, Paprika, Einplanen) ist zu sehen, danach geht es direkt zum Tag mit Rückgängig.

## Geändert
- **Kleinere Meldungen:** Die Hinweise mit „Rückgängig“ sind kompakter und lassen sich mit einem X wegklicken.
- **Kein Montag mehr von selbst:** „Nächste Woche einplanen“ beim Übernehmen setzte neue Rezepte fast immer auf Montag; jetzt entscheidet ihr den Tag.
- **Fehler beim Übernehmen** stehen direkt unter dem Knopf statt auf einer leeren Seite.

# 0.12.1 · 19.11.2026

## Neu
- **Neues finden in der Leiste:** Stöbern, Rezept-Links und Ideen haben jetzt einen eigenen Bereich mit Kompass-Symbol, auf dem Handy unten in der Leiste.
- **Suche löschen:** Ein X im Suchfeld leert die Suche, bei Neues finden und in der Sammlung.

## Geändert
- **Kein Zoom auf dem iPhone:** Tippt man in ein Suchfeld, vergrößert Safari die Seite nicht mehr.
- **Rezepte ist nur noch die Sammlung:** Die Reiter „Sammlung | Neues finden“ sind weggefallen.

# 0.12.0 · 18.11.2026

## Neu

- **Stöbern bei Eat Smarter:** zweite Quelle neben Chefkoch, nur Mittagsgerichte, mit Kalorien.
- **Stöbern bei Cookidoo:** dritte Quelle, ab 4 Sternen. Übernommene Rezepte bringen ihre Thermomix-Schritte mit, die Tipps landen als Notiz in Paprika.

## Geändert

- **Sammlung | Neues finden:** feste Reiter oben auf beiden Seiten statt eines Schalters, der beim Wechsel springt.
- **Laden sichtbar:** Vom Klick auf einen Saison-Chip oder „Suchen“ bis zur Antwort stehen Platzhalter an der Stelle der Treffer; ein angetippter Treffer pulsiert, bis die Vorschau da ist.

# 0.11.1 · 18.11.2026

## Geändert

- **Tage ziehen:** In der Woche lässt sich ein Tag am Griff auf einen anderen ziehen, die beiden tauschen ihre Gerichte. Das Menü bleibt als zweiter Weg.
- **Menü auf dem Handy:** „Mehr“ öffnet als Blatt vom unteren Rand und scrollt in sich, damit auch lange Menüs ganz erreichbar sind.
- **„Verschieben auf“** steht im Tagesmenü an erster Stelle.

# 0.11.0 · 18.11.2026

## Neu

- **„Wie war's?“ aufs Handy:** Nach dem Mittagessen fragt Tischlein über Home Assistant, die Antwort ist ein Knopf in der Mitteilung.
- **Entwurf von selbst:** Freitags steht der Entwurf für die nächste Woche bereit, mit „Freigeben“ in der Mitteilung; sonntags eine Erinnerung.
- **Kinder-OK lernt mit:** „Gut“ als erste Bewertung macht ein Rezept Kinder-OK, auch in Paprika; zurücknehmbar.
- **Saison:** Gerichte mit Gemüse und Obst der Saison kommen öfter; sichtbar am Gericht, als Filter „Jetzt Saison“ und beim Stöbern.
- **Stöbern bei Chefkoch:** unter Rezepte → Neues finden, ab 4 Sternen, mit Vorschau und Übernahme nach Paprika.
- **Wunschliste:** „Nächste Woche einplanen“ am Rezept und in der Vorschau eines Web-Rezepts.
- **Vorschläge prüfen:** Das LLM schlägt Thema und Kochzeit vor, ihr bestätigt.

## Geändert

- Die Leiste hat drei Bereiche: Woche, Einkauf, Rezepte. Ideen liegen unter Rezepte → Neues finden, der Rückblick unter der Woche.
- Der Grund „Reste“ für einen freien Tag heißt „Reste vom Vortag“.
- Der Rückblick lässt Wochen weg, in denen nichts gekocht wurde.
- `/api/plan` zeigt Nachträge statt des Geplanten.

## Einrichten

- Neue Zeiten in `tischlein.toml` unter `[erinnerung]`: `bewertung`, `entwurf`, `freigabe` (ohne Eintrag: 13:00, Fr 17:00, So 18:00; leer = aus).
- Für die Knöpfe in den Mitteilungen braucht Home Assistant die erweiterte Automation `notify_tischlein` und `tischlein_antwort` (siehe docs/betrieb.md).

# 0.10.0 · 18.11.2026

- Woche aufgeräumt: pro Tag nur Gericht, Portionen und „Mehr“; dort alle Änderungen des Tages („Tauschen“ heißt jetzt „Anderes Gericht“); vergangene Tage kompakt; „Woche freigeben“ oben beim Status
- Rückgängig: jede Planänderung meldet sich unten und lässt sich zurücknehmen, solange danach nichts anderes geändert wurde
- Freigegebene Wochen werden nicht mehr neu gewürfelt, auch nicht von Home Assistant
- Einkaufsliste: Abgehaktes rutscht unter „Im Wagen“, der Zähler zählt mit, kompaktere Zeilen, Löschen lässt sich rückgängig machen
- Ideen: „Ideen dazu“ holt Vorschläge für ein bestimmtes Thema; Vorrat pro Thema und Zum Ausprobieren stehen jetzt hier
- Paprika-Export hochladen ist in die Einstellungen gezogen

# 0.9.0 · 18.11.2026

- Woche umstellen: unter „Mehr“ pro Tag ein Gericht auf einen anderen Tag verschieben (auch nach der Freigabe), ein bestimmtes Rezept wählen, das Thema für diese Woche wechseln oder „Reste morgen“
- Gekochtes nachtragen, auch ohne Plan und ohne Rezept: zählt für Rückblick, Rotation, Bewertung und Kalender
- Die Einkaufsliste wird bei der Freigabe gesammelt und folgt danach jeder Änderung am Plan
- Rezepte aus dem Netz: einen Link von Chefkoch & Co. teilen oder einfügen, Vorschau ansehen und mit Foto, Quelle und „Neu“ nach Paprika übernehmen; für das iPhone gibt es einen Kurzbefehl (README)
- Einkaufsliste auf dem Handy: lange Mengen brechen nicht mehr mitten im Wort um, Löschen ist ein Papierkorb
- Menüs schließen sich bei Klick daneben, die Tagesaktionen stehen in einer eigenen Zeile

# 0.8.1 · 10.11.2026

- Auf der Einkaufsliste lässt sich jede Zeile löschen, auch gesammelte Zutaten (z. B. was noch zu Hause ist)
- Gelöschte und abgehakt entfernte Zutaten bleiben bei „Neu sammeln“ weg, solange kein anderes Gericht sie braucht
- Gelöschtes verschwindet auch aus Bring und kommt von dort nicht zurück

# 0.8.0 · 10.11.2026

- Bring in beide Richtungen: Einträge und Haken gehen automatisch nach Bring und zurück, in Bring Neues kommt unter „Aus Bring“ dazu (Einstellungen → Bring → „Automatisch abgleichen“)
- Die Wochenseite springt nicht mehr, wenn man Frei, Tauschen, Portionen oder Bewertung drückt
- „Neu sammeln“ behält, was schon abgehakt ist

# 0.7.0 · 10.11.2026

- Einkaufsliste offline und live: abhaken ohne Empfang, Änderungen der anderen erscheinen nach Sekunden
- „An Bring“: offene Einträge über Home Assistant auf die Bring-Liste, Liste wählbar in den Einstellungen; „Teilen“ als Text
- Kochansicht mit umgerechneten Mengen, großen Schritten, Bildschirm bleibt an
- Was die Kinder nicht mögen (Einstellungen): solche Gerichte kommen zuletzt dran
- Schnelle Tage: Gerichte bis 30 Minuten
- Rezeptsuche nach Zutaten (Reste verwerten)
- Meldung bei Freigabe der Woche, dunkler Modus

# 0.6.0 · 10.11.2026

- Portionen pro Gericht in der Woche (− und +), Standard aus `[plan] portionen`; die Einkaufsliste rechnet die Rezepte darauf um
- Einkaufsliste nach Zutaten zusammengeführt und nach Gang sortiert, darunter die Rezepte, auch ohne LLM
- Einstellungen mit Zahnrad-Symbol

# 0.5.2 · 10.11.2026

- iPhone: Die Auswahl unter „Frei“ wird nicht mehr links abgeschnitten

# 0.5.1 · 10.11.2026

- iPhone: Die Leiste unten bleibt beim Scrollen stehen, auch als App vom Home-Bildschirm
- Einkaufsliste: Alle abhaken und Abgehakte entfernen

# 0.5.0 · 10.11.2026

Neue Oberfläche, vor allem fürs iPhone:
- Woche: das nächste Gericht mit Foto und dem Vorbereitungshinweis für morgen; Vorschaubilder für jeden Tag
- iPhone: Navigation unten mit Beschriftung; Symbol für den Home-Bildschirm (Safari → Teilen → Zum Home-Bildschirm)
- Einkauf: schneller etwas dazuschreiben, Gerichte der Woche mit Bildern
- Rückblick: übersichtlichere Zahlen, lange nicht gegessene Lieblingsgerichte mit Bildern

# 0.4.1 · 10.11.2026

- Einkaufsliste: Einträge von Hand lösen eine Meldung an Home Assistant aus (HA_WEBHOOK_URL)
- Übernommene KI-Ideen bekommen in Paprika die Kategorie „KI“
- Formular „Etwas dazuschreiben“: Hinweistext überlappte den Knopf
- CSS/JS mit Versions-Parameter, kein veralteter Browser-Cache nach Updates

# 0.4.0 · 10.11.2026

- Ideen: Vorschläge gezielt pro Thema
- Agenten-Umgebung: schlankere CLAUDE.md, Architekturtest für reine Module, JS-Syntaxprüfung, Pre-commit-Hook
- Docker-Image installiert nur noch Python und uv (Build-Fix)
- tischlein.toml: Kommentare korrigiert

# 0.3.0 · 10.11.2026

- Tage ohne Mittagessen: „Frei“ pro Tag mit Grund, Feiertage in Baden-Württemberg automatisch
- Bewertung nach jedem Essen (Gut / Ging so / Nie wieder), steuert die Rotation
- Einkaufsliste aus dem Wochenplan, mit LLM zusammengefasst und nach Gang sortiert, zum Abhaken
- Ideen: neue Gerichte vom LLM passend zu euren Vorlieben, Übernahme nach Paprika
- Vorbereitungs-Erinnerung am Vorabend über Home Assistant, /api/heute und /api/morgen
- Rückblick über die letzten Wochen
- Anzeige, wer angemeldet ist (Cloudflare Access)
- LLM-Anbindung (OpenAI-kompatibel, z. B. LiteLLM) in den Einstellungen
- Datenbankschema über Alembic; bestehende Datenbanken werden beim Start angehoben

# 0.2.0 · 10.11.2026

- Rezepte-Seite mit Alpine.js, Fotos und Zutaten, Papierkorb mit Rückgängig
- Paprika-Abgleich im Hintergrund mit Fortschrittsanzeige auf jeder Seite
- Automatischer Abgleich: alle 15 Minuten Prüfung der Paprika-Änderungszähler, Abgleich nur bei Änderungen
- Einstellungen: Paprika-Felder eingeklappt, sobald verbunden
- Threadsicherer Datenbankzugriff (behebt sporadische Fehler bei vielen Bildern)
- Version sichtbar in der Seitenleiste und in /healthz

# 0.1.0 · 09.11.2026

Erste Version von Tischlein, dem Familien-Essensplan fürs Mittagessen.

- Wochenplan nach Thementagen aus Paprika-Rezepten, Kinder-OK zuerst, zwei Wochen Rotation
- Neu-Slot mit Mittagsgerichten und Rückmeldung „Hat geschmeckt / Nie wieder“
- Rezeptverwaltung mit Foto, Zutaten, Kategorien und Papierkorb, schreibt direkt nach Paprika
- Einstellungen: Paprika-Konto, Kalender-Abo fürs iPhone über geheimen Link
- Home Assistant: Sensor „Mittagessen heute“, Plan per Automation
- Image: ghcr.io/schowave/tischlein:0.1.0 (auch :0.1 und :latest)
