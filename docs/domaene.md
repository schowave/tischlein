# Domäne

Begriffe und Planungsregeln von Tischlein. Die Begriffe sind die Sprache der Oberfläche, der Tests und der
Commit-Nachrichten; die Spalte „Code“ nennt, wo sie im Code heißen.

## Domänensprache

| Begriff | Bedeutung | Code |
|---|---|---|
| Rezept | Aus Paprika importiert, Paprika ist die Quelle der Wahrheit | `Recipe` |
| Kategorie / Tag | Paprika-Kategorie, wird als Tag gelesen (case-insensitiv) | `Recipe.tags` |
| Thementag | Wochentag mit Protein-Thema, z. B. Mi = Fisch | `DayRule` |
| Kinder-OK | Tag für Rezepte, die die Jungs essen | `config.kid_tag` |
| Neu | Tag für Kandidaten, die noch ausprobiert werden | `config.new_tag` |
| Neu-Slot | Ein Tag pro Woche, an dem ein Neu-Rezept geplant wird | `config.new_slot` |
| Cooldown | Ein Rezept kommt frühestens nach N Wochen wieder | `config.cooldown_weeks` |
| Plan | Eine Woche Mittagessen, Status `entwurf` oder `freigegeben` | `WeekPlan` |
| Mahlzeit | Ein geplanter Tag im Plan | `Meal` |
| Verschieben | Zwei Tage einer Woche tauschen ihre Gerichte; das Thema bleibt am Wochentag, die Mahlzeit vermerkt „verschoben von …“; auch im freigegebenen Plan, nicht für vergangene Tage; freie Tage tauschen mit; ein Reste-Tag zieht mit seinem Gericht mit | `move` |
| Anderes Gericht | Für einen Tag ein anderes Rezept zum selben Thema würfeln (früher „Tauschen“); jedes schon gezeigte Gericht bleibt draußen, bis die Runde durch ist: erst die Kinder-OK-Gerichte zum Thema, dann die übrigen. Danach bleibt das Gericht stehen, die Tageskarte verweist auf „Rezept wählen“ und den Themenwechsel, der nächste Klick beginnt von vorn. Das Thema selbst wechselt „Anderes Gericht“ nie; an einem Reste-Tag geht es nicht | `swap` |
| Rezept wählen | Ein bestimmtes Rezept von Hand auf einen Tag legen; bleibt beim Neu-Würfeln der Woche stehen; was schon gegessen ist (vergangene Tage, Bewertetes, samt Reste-Tag), bleibt dabei, wie es war; Cooldown, Kinder-OK und Abneigungen nur als Hinweis; ein von Hand gewähltes Neu-Rezept ersetzt den Neu-Slot der Woche | `choose`, `Meal.chosen` |
| Reste-Tag | Am Kochtag markiert („Reste morgen“): der nächste Tag mit Mittagessen isst die Reste, kein Kochen, kein Einkauf, sein Thema entfällt diese Woche; zählt nicht als eigene Mahlzeit; nur innerhalb der Woche | `set_leftovers`, `Meal.leftovers` |
| Themenwechsel | Ein Tag bekommt für eine Woche ein anderes Thema (oder „beliebig“); bleibt beim Neu-Würfeln stehen; am Neu-Slot-Tag wird das Neu-Rezept dann zum neuen Thema gesucht | `set_theme`, `themedays` |
| Rückgängig | Nimmt die letzte Planänderung einer Woche zurück (eine Stufe), nur solange die Woche seitdem unverändert und nichts darin neu bewertet ist; Löschen auf der Einkaufsliste ebenso | `undo`, `restore_items` |
| Im Wagen | Abgehakte Zutaten, unten auf der Einkaufsliste eingeklappt | |
| Was ist neu | Die Änderungen jeder Version für die Familie, neueste oben; nach einem Update weist die Seite einmal darauf hin, ist eine neue Version auf dem Server, bietet sie „Neu laden“ an | `changelog.md`, `/neu`, `update.js` |
| Nachtrag | Gekochte Mahlzeit, die nicht vom Planer kommt: „stattdessen“ ersetzt das geplante Gericht des Tages, an Tagen ohne Plan kommt sie dazu; zählt für Cooldown, Rückblick, Bewertung und Rückmeldung; auch als Freitext ohne Paprika-Rezept (dann nur Rückblick); Kalender und Home Assistant zeigen das tatsächlich Gekochte | `Cooked`, `with_cooked`, `cooked` |
| Gab's nicht | Das geplante Gericht wurde nicht gekocht und nichts trat an seine Stelle: ein Nachtrag ohne Rezept und Namen. Der Tag gilt als frei, das Gericht zählt nicht (Cooldown, Rückblick), sein Reste-Tag wird neu geplant; „Doch gekocht“ nimmt es zurück, auch den Reste-Tag, solange der noch das Gericht von damals hat und weder bewertet noch nachgetragen ist. Geht nicht für schon Bewertetes und nicht an einem Tag mit Nachtrag (der bleibt); bis dahin lässt sich der Tag weder bewerten noch umplanen (anderes Gericht, Rezept wählen, verschieben, frei, Reste, Thema, „Doch kochen“) | `set_not_cooked`, `Cooked.nothing` |
| Nicht bestätigt | Gericht im Rückblick ohne Bewertung und Nachtrag; in freigegebenen Wochen zählt es trotzdem als gekocht | `review_view` |
| Rückmeldung | Nach einem Neu-Rezept: `ok` (in die Rotation) oder `nein` (nie wieder) | `Feedback` |
| Bewertung | Nach jedem Essen: gut / mittel / schlecht (auf der Seite „Gut“, „Ging so“, „Kam nicht an“), eine pro Mahlzeit und Person oder ohne Namen; die Seiten nehmen sie nur für das Gericht an, das an dem Tag auf dem Tisch stand (Nachtrag, sonst das geplante); mehrere ergeben zusammen ein Urteil (Durchschnitt, uneinig = „Ging so“); steuert die Gewichtung; als gekocht (Cooldown, Rückblick) zählt sie nur, solange das Gericht noch an seinem Tag steht; „gut“ als allererste Bewertung macht ein Rezept Kinder-OK (auch in Paprika; ein Neu-Rezept kommt wie bisher in die Rotation), zurücknehmbar in der Meldung oder über den Kinder-OK-Schalter der Rezepte. Sind Kinder eingetragen, zählt dafür nur ein „gut“ eines Kindes oder ohne Namen; Home Assistant fragt nach dem Mittagessen „Wie war's?“ mit Knöpfen | `ratings`, `rate`, `rating_tick` |
| Freier Tag | Kein Mittagessen (Urlaub, Feiertag, Kita, „Essen noch da“ …); Feiertage automatisch, „Doch kochen“ überstimmt; nicht zu verwechseln mit dem Reste-Tag eines Gerichts | `skipdays`, `holidays.py` |
| Einkaufsliste | Zutaten der Woche ohne Vorräte, auf die Portionen umgerechnet, gleiche Zutaten zusammengeführt und nach Gang sortiert (mit LLM oder per Regeln); gelöschte Zutaten bleiben für die Woche weg, solange kein anderes Gericht sie braucht; zum ersten Mal gesammelt bei Freigabe (oder von Hand), danach sammelt sie sich bei jeder Änderung der Gerichte selbst neu | `shopping.py`, `shopping`, `shopping_removed` |
| Bring-Übergabe | Einkaufsliste → Bring über Home Assistant, nur auf Knopfdruck und nur in diese Richtung: Tischlein plant, in Bring wird eingekauft. Tischlein merkt sich pro Woche, was es übergeben hat, und schickt danach nur den Unterschied (neu, andere Menge, weg). Ein Haken in Tischlein heißt „nicht nach Bring“; Abgehaktes und Gelöschtes wird beim nächsten Übergeben aus Bring entfernt. Aus Bring kommt nichts zurück | `send_to_bring`, `bring_status`, `bring_sent` |
| Abneigung | Zutat, die die Kinder zusammen oder eine einzelne Person nicht mögen (Einstellungen); solche Rezepte plant Tischlein zuletzt. Ein Wort trifft sich selbst, seine Mehrzahl und das Ende eines zusammengesetzten Worts („Pilze“ findet „Steinpilze“), aber kein anderes Lebensmittel („Lauch“ nicht „Knoblauch“, „Butter“ aber „Knoblauchbutter“) | `dislikes`, `avoid` |
| Schneller Tag | Tag mit wenig Zeit: Gerichte bis 30 Minuten zuerst; ein Reste-Tag bleibt, wie er ist | `quickdays`, `quick` |
| Portionen | Pro geplantem Gericht, Standard aus dem Wochenschema; skaliert die Mengen | `config.portions`, `servings` |
| Familie | Wer mitisst: Angemeldete kommen über ihre Adresse von selbst dazu, Kinder und andere von Hand. Jede Person hat einen Namen, „Kind“ oder „Erwachsen“, eigene Abneigungen und Allergien | `family`, `save_member` |
| Allergie | Zutat, die eine Person nicht verträgt (auch Gruppen wie Laktose, Gluten, Nüsse, und was man dafür schreibt: „Fische“, „Laktoseintoleranz“, „Zöliakie“); solche Rezepte plant Tischlein nie von selbst, von Hand nur mit Hinweis. Gelesen werden Rezeptname und Zutatenzeilen aus Paprika, keine Spuren; im Zweifel fällt eher zu viel weg | `allergens.py`, `allergy_hits`, `forbidden` |
| Muss weg | Was im Kühlschrank liegt und bald gekocht werden soll, unter der Woche eingetragen; bevorzugt Gerichte damit ab der nächsten Planung oder dem nächsten „Anderes Gericht“, ändert von selbst nichts; nach 14 Tagen vergessen | `use_up`, `USE_UP_DAYS` |
| Angebrochene Packung | Verderbliches, von dem ein Gericht nur einen Teil der Packung braucht (Sahne, Lauch …); ein zweites Gericht damit in derselben Woche ist wahrscheinlicher | `opened_packs`, `packs` |
| Vorbereitung | Was vor dem Kochtag zu tun ist, aus den Zutaten gelesen; jede Aufgabe weiß, wie viele Tage vorher sie beginnt (großes TK-Stück 2, Hefeteig am selben Morgen), und lässt sich abhaken, auch aus der Mitteilung | `prep.py`, `PrepTask`, `prep_done` |
| Wochenschema | Themen der Wochentage, Neu-Slot, Cooldown, Portionen, Vorräte und Meldezeiten; aus `tischlein.toml`, in den Einstellungen überschreibbar. Gilt ab der nächsten Planung, geplante Wochen behalten ihre Gerichte | `apply_schedule`, `wochenschema` |
| Paprika-Plan | Freigegebene Woche auf Knopfdruck in den Wochenplan von Paprika, nur in diese Richtung und nur der Unterschied zum letzten Mal; in den Einstellungen einzuschalten, noch nicht mit einem echten Konto erprobt | `send_to_paprika_plan` |
| Störung | Meldung an Home Assistant, wenn der Abgleich mit Paprika dreimal hintereinander oder der Entwurf dreimal ausfällt; einmal, bis es wieder klappt | `_fault` |
| Saison | Gemüse und Obst, das in Deutschland gerade Saison hat (Feld und Lager; Ganzjähriges, TK und Dose zählen nicht); gewichtet den Plan, schließt nie aus; sichtbar am Gericht, als Filter „Jetzt Saison“ und als Vorschläge beim Stöbern | `season.py`, `plan_weights` |
| Wunschliste | Rezepte mit „Nächste Woche einplanen“: Gibt es für die nächste Woche schon einen Entwurf, kommt das Rezept sofort hinein, sonst in den nächsten Entwurf einer kommenden Woche, am passenden Thementag, als von Hand gewählt | `wishes`, `add_wish` |
| Einplanen am Tag | Beim Übernehmen eines Web-Rezepts wählt die Familie selbst einen Tag der nächsten Woche; das Rezept steht dort wie von Hand gewählt. Gibt es noch keinen Plan, entsteht der Entwurf mit; ein Rückgängig nimmt beides zurück | `plan_on` |
| Vorschlag | Das LLM schlägt für Mittagsgerichte ohne Thema ein Thema und ohne Kochzeit eine Zeit vor; passen mehrere Themen, gilt das zuerst genannte (Thementage vor Themen ohne Tag wie „Vegetarisch“); die Familie bestätigt oder lehnt ab (wird dann nicht wieder gefragt); passte kein Thema, wird nach einer Änderung der Themen wieder gefragt; ein Thema geht als Kategorie nach Paprika, die Zeit bleibt als Schätzung in Tischlein. Nach jedem Paprika-Abgleich holt Tischlein die Vorschläge für neue Rezepte selbst (mit LLM), meldet sie an Home Assistant, und „Rezepte“ in der Leiste zeigt die Zahl der offenen | `proposals.py`, `proposals`, `cooktimes` |
| Stöbern | Suche bei Chefkoch (mindestens 4 Sterne, ohne Plus-Rezepte, über deren inoffizielle App-Schnittstelle) bei Eat Smarter (nur Mittagsgerichte, aus der Suchseite gelesen), bei Cookidoo (mindestens 4 Sterne, Suchindex der Seite) oder bei Food with Love (nur Hauptgerichte und Beilagen, das Gesuchte steht im Namen oder in den Zutaten), umschaltbar; statt Gerichten auch Kuchen (siehe dort); Treffer werden nicht gespeichert, ein Treffer öffnet die Vorschau eines Web-Rezepts | `search_web`, `webrecipe.SOURCES`, `search_results`, `eatsmarter_results`, `cookidoo_results`, `foodwithlove_results` |
| Kuchen | Zweite Art beim Stöbern, neben Gerichten: bei jeder Quelle nur deren Kuchen und Gebäck. Die Vorschau wählt die Kategorie `Kuchen` vor und bietet weder Hauptspeise noch Themen noch einen Tag an, denn damit wäre es ein Mittagsgericht; Kuchen kommen nie von selbst in den Plan | `webrecipe.KINDS`, `cake_tag`, `web_view` |
| Entwurf von selbst | Freitags legt Tischlein den Entwurf der nächsten Woche an und meldet ihn mit „Freigeben“; sonntags erinnert es einmal; freigeben tut nur die Familie | `draft_tick`, `approve_tick` |
| Web-Rezept | Rezept von einer fremden Seite (z. B. Chefkoch), per Link geholt; bei Cookidoo kommen Schritte und Tipps aus derselben Adresse als JSON (`cookidoo_details`), bei Food with Love liest Tischlein sie aus dem Beitragstext (`foodwithlove_recipe`); nach einer Vorschau übernommen landet es mit „Neu“, Quelle und Foto (JPEG) in Paprika; gibt es die Quelle schon, wird nicht doppelt übernommen | `webrecipe.py`, `accept_web_recipe` |

## Planungsregeln

1. Für jeden Thementag wählt der Planer ein Rezept mit dem Thema-Tag.
2. Normale Tage: nur Kinder-OK-Rezepte. Gibt es keins, fällt er auf alle Rezepte des Themas
   zurück und vermerkt das als Grund.
3. Rezepte, die innerhalb des Cooldowns gekocht wurden (freigegebene Pläne), und Rezepte, die
   diese Woche schon drin sind, scheiden aus. Bleibt nichts übrig, nimmt er das am längsten
   nicht gekochte.
4. Unter den Kandidaten wählt er gewichtet zufällig nach Paprika-Bewertung (Gewicht = Sterne + 1).
5. Neu-Slot: ein Rezept mit Tag `Neu` und ohne Rückmeldung, das ein Mittagsgericht ist
   (Kategorie `Hauptspeisen` oder ein Protein-Thema), bevorzugt passend zum Thema. Gibt es keins,
   gilt die normale Regel. Der Hinweis „sichere Komponente dazu“ steht in der Mahlzeit.
6. Rückmeldungen überlagern Paprika-Tags lokal: `ok` macht ein Rezept Kinder-OK und nicht mehr
   neu, `nein` schließt es aus. Rückmeldungen überleben einen erneuten Import.
7. Freie Tage (Feiertage aus `feiertage_land`, von Hand markierte Tage) bekommen kein Gericht.
8. Bewertungen gewichten: gut = 1, mittel = 0, schlecht = −1, Faktor 1 + 0,6 × Mittelwert
   (0,4 bis 1,6) auf die Wahrscheinlichkeit. Jede Mahlzeit zählt einmal: erst der Durchschnitt der
   Personen, dann der über die Mahlzeiten. „Nie wieder“ setzt die Rückmeldung `nein`; „gut“ für
   ein Neu-Rezept setzt `ok`.
9. Abneigungen (Einstellungen): Rezepte, deren Zutaten eine davon nennen, nur wenn zum Thema nichts
   anderes übrig ist; der Grund steht in der Mahlzeit. Der Neu-Slot meidet sie ganz.
10. Schnelle Tage: zuerst Rezepte bis 30 Minuten (`total_time`) oder mit Kategorie `Schnell`, sonst
    die normale Regel mit Grund. Ein Entwurf wählt den Tag beim Umschalten neu.
11. Themenwechsel ersetzt das Thema eines Tages für eine Woche („Beliebig“ = jedes Mittagsgericht);
    der Neu-Slot sucht dann zum neuen Thema.
12. Von Hand gewählte Rezepte bleiben beim Neu-Würfeln stehen, mit ihrem Reste-Tag. Ein von Hand
    gewähltes Neu-Rezept füllt den Neu-Slot; der Slot-Tag bekommt dann ein normales Gericht.
13. Ein Reste-Tag gehört zum Gericht des Mittagessens davor; ändert sich das, wird er normal geplant.
    Auch ein Nachtrag mit einem anderen Gericht ändert es, solange der Reste-Tag nicht vorbei ist.
    Die Portionen des Gerichts davor bleiben, wie sie sind; mehr stellt die Familie selbst ein.
14. Gekocht ist, was in einem freigegebenen Plan steht (ohne Reste-Tage) oder nachgetragen wurde;
    ein Nachtrag ersetzt das geplante Gericht seines Tages (Cooldown, Rückblick, Kalender).
    Bestätigen muss es niemand: Eine Bewertung bestätigt, „Gab's nicht“ nimmt das Gericht heraus. In
    einem Entwurf zählt nur, was bewertet oder nachgetragen ist; Bewertetes bleibt beim Neu-Planen stehen.
15. Eine freigegebene Woche wird nicht neu gewürfelt (weder ganz noch ein Tag); ändern lässt sie
    sich nur gezielt: Verschieben, Rezept wählen, Thema, Reste, freier Tag, Nachtrag.
16. Saison: Rezepte mit Saisonzutat kommen 1,5-mal so wahrscheinlich; mit einer klaren Saisonzutat
    außerhalb ihrer Zeit (Spargel, Erdbeeren, Rhabarber, Bärlauch, Kürbis, Grünkohl, Pfifferlinge)
    nur mit 0,3. Der Faktor multipliziert sich mit dem aus den Bewertungen. Von Hand geht immer alles.
17. Wunschliste: Gewünschte Rezepte stehen im Entwurf einer kommenden Woche wie von Hand gewählt,
    am ersten freien Tag mit passendem Thema, sonst am ersten freien Tag; die laufende Woche lässt
    die Wunschliste in Ruhe.
18. Allergien: Rezepte, deren Zutaten eine nennen, plant Tischlein nie, auch wenn sonst nichts übrig
    ist; der Tag bleibt dann ohne Gericht. Von Hand und über die Wunschliste geht es, mit Hinweis.
19. Muss weg: Rezepte, die etwas davon brauchen, kommen 6-mal so wahrscheinlich, bis ein Gericht der Woche
    es verbraucht (nur Gerichte ab dem Tag des Eintrags zählen: Was davor übrig blieb, muss noch weg).
20. Angebrochene Packungen: Teilt ein Rezept Verderbliches mit einem Gericht, das schon in der Woche
    steht, kommt es 2-mal so wahrscheinlich.
21. Tage, die nach einer Änderung des Wochenschemas kein Thema mehr haben, behalten in geplanten Wochen
    ihr Gericht und ihr Thema und lassen sich ändern; erst „Woche neu planen“ folgt nur dem neuen Schema.
