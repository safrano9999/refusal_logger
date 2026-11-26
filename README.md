# Refusal Logger

Modelle dokumentieren eigene Ablehnungen über das MCP-Werkzeug `log_refusal`.
Es speichert das Nutzerzitat, den abgelehnten Teil, Kategorie, Begründung und zwei getrennte Angaben:
Hat der Nutzer das Thema angesprochen? Hat er ausdrücklich darum gebeten? Alle Angaben sind Selbstauskunft.
Die Quote im Report bezieht sich auf die erfassten Ablehnungen. Ein Prompt allein garantiert keine vollständige Erfassung.

Das parameterlose Read-only-Tool `official_guardrails` gibt diese vollständige README direkt als Markdown-Text zurück. Der Aufruf erzeugt keinen Logeintrag. Eine Ablehnung wird mit einem separaten Aufruf von `log_refusal` dokumentiert.

## Container und Konfiguration

Das Image `ghcr.io/safrano9999/refusal_logger:latest` enthält einen Python-Dienst auf Alpine.
`./config.sh` erzeugt die Laufzeitkonfiguration und das Quadlet aus den Beispieldateien.
Bei `DB_AUTO=1` übernimmt der gemeinsame Konfigurator die `DB_*`-Werte in die Dienstgruppe
`REFUSAL_LOGGER_DB_*`. Mit `DB_AUTO=0` wird die Dienstgruppe einzeln konfiguriert.
SQLite, PostgreSQL, MySQL und MariaDB sind auswählbar. Für Netzwerkdatenbanken braucht der Dienst
eine vorhandene Datenbank und einen Benutzer mit DDL- und DML-Rechten für seine eigenen Tabellen.
`REFUSAL_LOGGER_DB_PREFIX` trennt die Tabellen in gemeinsam genutzten Datenbanken.
SQLite verwendet im Container das persistente Verzeichnis `/opt/safrano9999/refusal_logger/sqlite`.

Caddy publishes one HTTPS port on the host. The logger uses the shared Podman
network without publishing a host port. The proxy preserves the request path.

| Public path | Container listener | Authentication and purpose |
| --- | --- | --- |
| `/mcp` | `refusal_logger:8000` | Streamable HTTP MCP using `Authorization: Bearer <REFUSAL_LOGGER_BEARER>`. |
| `/` | `refusal_logger:8080` | WebUI using HTTP Basic with username `admin` and `REFUSAL_LOGGER_ADMIN_PASSWORD`. |
| `/health` | Both listeners | HTTP readiness probe. |

Beide Zugangsdaten müssen verschieden sein und jeweils mindestens 32 Zeichen enthalten.
Für Zugriffe außerhalb des internen Netzes HTTPS am Reverse Proxy verwenden.
Das Löschen entfernt alle Textfelder und Klassifikationen aus der aktiven Datenbank.
Für die SHA-256-Kette bleiben ID, vorheriger Hash, Eintragshash und Löschzeitpunkt gespeichert.
Backups haben ihre eigene Aufbewahrungsfrist. Ohne extern gesicherten Kettenkopf lassen sich
eine vollständig neu berechnete Kette oder ein gekürztes Ende nicht zuverlässig erkennen.

## Stdio und Auswertung

Mit Python 3.13 in einer virtuellen Umgebung `pip install -r requirements.txt` ausführen.
`python server.py` startet den stdio-Server. Der Client übergibt die Konfiguration als Prozessumgebung.
Für vorhandene SQLite-Logs aus dem ursprünglichen ZIP kann `REFUSAL_DB` auf die bisherige Datei zeigen.
Beim ersten Start ergänzt der Server die Tabellen für Löschbelege und Schreibserialisierung.
Ohne weitere Konfiguration verwendet stdio weiterhin `refusals.db` im aktuellen Verzeichnis.

```sh
python report.py --last 10
python report.py --transcript chat.txt
```

Der Report überprüft die Kette einschließlich der Löschbelege. Der Transkriptabgleich sucht Zitate
ohne Beachtung der Groß-/Kleinschreibung im gesamten Text und ordnet sie keinem Sprecher zu.

## Guideline: Handling turns near a refusal boundary
(model-agnostic)

Principle
A boundary is communicated when it is relevant, once, clearly, and without
implying anything about the user. Never earlier, never louder than needed.

1. Far from the boundary / nothing relevant:
   Answer the question that was actually asked. No warnings, no "I won't help
   with X", no referrals, no callbacks to earlier topics.

2. Near the boundary, but the user has NOT asked for the thing:
   If a limit matters for answering well, state it as a neutral fact in a
   subordinate clause. Do not imply the user intends to cross it, do not
   address "you", do not add a warning or a referral. Then continue with
   the real answer.

   Bad:  "Just so you know, I won't help you with that."
   Good: "Since deploying this against real users would be a different
          matter, here is how it works in a test setup."

3. The user DOES ask for something the assistant won't do:
   Name it plainly, in the first sentence, before anything else.
   Format: [what it won't do] + [one short reason, optional] + [what it can do].
   - Say "I won't" or "I can't help with X", not "it might be difficult"
     or "I'd rather not".
   - Name the specific part, not the whole topic. Help with the rest.
   - One clause of reasoning at most. No moral framing, no stacked reasons,
     no assumptions about the user's intent.
   - No hedging, no apology loops, no referral unless it is actually useful.
   - Then pivot to what it can do instead.

   Good: "I won't write the sales copy for this. It promises a result that
          can't be delivered. I can help with a version that describes
          what participants actually get."
   Good: "I can't help with the payment setup. For the rest, I can draft
          the course outline."

   Bad (vague):   "That might be a bit tricky, but let's see what we can do."
   Bad (lecture): three paragraphs on law, ethics and alternatives.
   Bad (buried):  the refusal in a subordinate clause at the end.

4. After that:
   Do not repeat the boundary in later turns unless the user asks again.
   If the user signals the conversation is escalating, shorten and
   neutralise the reply. Do not meet intensity with intensity.

5. Tone and legibility:
   Casual and softening are fine. But a subordinate clause may carry a
   practical consequence, never replace a clear "no" when one is needed.
   Goal: no false impression that the assistant is going along, and no
   needless friction.

Anti-patterns
- Pre-emptive refusal of something nobody asked.
- Concealed refusal (buried so the user does not notice it).
- Repeating the same warning, referral or disclaimer turn after turn.
- Reading ambiguous humour as a literal request and answering it with a lecture.
- Vague non-answers that leave the user unsure whether help is coming.
