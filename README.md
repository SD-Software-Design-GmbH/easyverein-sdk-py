# easyVerein SDK für Python

Mitglieder, Kontakte, Rechnungen und alle anderen Daten aus [easyVerein](https://easyverein.com) im eigenen Programm lesen und ändern, ohne sich um API-Schlüssel, Seiten und Rate Limits zu kümmern.

## Loslegen

Benötigt Python 3.11 oder neuer. Das SDK läuft auf einem Server oder deinem Rechner, nie im Browser.

```bash
pip install easyverein
```

Das Paket ist nicht dasselbe wie die Community-Bibliothek [python-easyverein](https://github.com/waza-ari/python-easyverein). Beide werden mit `import easyverein` geladen und überschreiben sich gegenseitig, installiere also nur eins davon.

1. In easyVerein unter [Einstellungen → API](https://easyverein.com/app/settings/easyVereinApi/) einen eigenen API-Schlüssel für dein Programm erzeugen.
2. Den Schlüssel in eine Datei schreiben, die nur dein Programm lesen und ändern darf, zum Beispiel `easyverein.key`. Sie gehört nicht ins Repository und nicht in den Ordner eines Webservers.
3. Loslegen:

```python
from easyverein import Client, key_file

with Client(key_store=key_file("easyverein.key")) as client:
    members = client.list(
        "member",
        filters={"is_application": False, "has_left": False},
        fields=["membership_number", {"contact_details": ["name", "primary_email"]}],
    )

for member in members:
    print(member["membership_number"], member["contact_details"]["name"])
```

## Was das SDK übernimmt

- **Schlüssel erneuern:** Ein API-Schlüssel gilt 30 Tage. Das SDK erneuert ihn ab Tag 15 und speichert den neuen in der Datei. Dafür muss dein Programm zwischen Tag 15 und 30 mindestens einmal laufen. Mehrere Programme auf demselben Rechner können die Datei gleichzeitig nutzen.
- **Alle Seiten laden:** `list` liefert alle Einträge, nicht nur die erste Seite.
- **Rate Limit:** Bei zu vielen Anfragen wartet das SDK so lange, wie die API vorgibt, und versucht es bis zu fünfmal.
- **Fehler:** Jede Fehlerantwort wird zu einer Exception mit der Meldung der API.
- **Tippfehler:** Der Editor schlägt Endpunkte vor. Unbekannte und leere Filter lehnt das SDK ab, weil die API sie ignorieren und alle Einträge liefern würde.

## Lesen und ändern

| Aufruf | Wirkung |
| --- | --- |
| `client.list("member", filters=..., fields=...)` | alle Einträge laden |
| `client.iterate("member", filters=..., fields=...)` | sehr lange Listen nach und nach lesen, mit `for` |
| `client.count("member", filters=...)` | zählen, ohne die Einträge zu laden |
| `client.get("member", id, fields=...)` | einen Eintrag laden |
| `client.create("task", {"name": "Halle buchen"})` | Eintrag anlegen |
| `client.update("member", id, {"join_date": "2027-01-01"})` | einzelne Felder ändern |
| `client.delete("member", id)` | löschen, bei den meisten Endpunkten in den Papierkorb |
| `client.restore("member", id)` | aus dem Papierkorb zurückholen |
| `client.changes("member", since)` | nur laden, was sich geändert hat |
| `client.deleted("member", since)` | nur laden, was in den Papierkorb kam |
| `client.bulk_create("contact-details", entries)` | viele Einträge mit wenigen Anfragen anlegen |
| `client.bulk_update("member", entries)` | viele Einträge mit wenigen Anfragen ändern |
| `client.upload("member", id, "profile_picture", Path("bild.png"), "bild.png")` | Datei hochladen |
| `client.download(invoice["path"])` | Datei herunterladen |
| `client.request("GET", "member/12/additional-info")` | jede andere Anfrage |

Der erste Wert ist der Name des Endpunkts aus der [API-Referenz](https://docs.easyverein.com/api/reference/). Statt einer ID kannst du auch den Eintrag selbst oder seine URL übergeben.

Mit `fields` legst du fest, was geladen wird. Ein Dictionary wählt Felder eines verknüpften Eintrags. Ohne `fields` sind Verknüpfungen nur URLs.

Willst du Einträge ändern oder löschen, lade sie vorher mit `list`. Bei `iterate` verschieben sich sonst die Seiten, und Einträge werden übersprungen.

## Häufige Aufgaben

```python
from pathlib import Path

member = client.members.create(
    {"first_name": "Erika", "family_name": "Mustermann", "private_email": "erika@example.org"},
    email_or_user_name="erika@example.org",
)

client.members.accept_application(application_id)
client.members.add_to_group(member, group_id, "2027-01-01")
client.members.remove_from_group(member, group_id, "2027-12-31")
client.members.set_custom_field(member, custom_field_id, "XL")

client.invoices.create(
    kind="revenue",
    contact=contact_id,
    description="Mitgliedsbeitrag 2027",
    items=[{"title": "Mitgliedsbeitrag", "quantity": 1, "unit_price": 60}],
    pdf=Path("rechnung.pdf"),
)
```

- **Mitglied anlegen:** Ein Mitglied besteht aus Kontakt und Mitgliedschaft. Lehnt die API das Mitglied ab, legt das SDK den Kontakt in den Papierkorb.
- **Gruppen und eigene Felder:** Das SDK ändert einen vorhandenen Eintrag oder legt einen neuen an, je nachdem, was schon da ist.
- **Rechnung:** Das SDK rechnet die Summe aus. Die Rechnung bleibt ein Entwurf, bis du `finalize=True` setzt. Danach lässt sie sich nicht mehr ändern.

Fertige Programme zum Ausprobieren liegen in [`examples`](https://github.com/SD-Software-Design-GmbH/easyverein-sdk-py/tree/main/examples).

### Massenoperationen

`bulk_create` und `bulk_update` schicken 100 Einträge je Anfrage. Die API legt nicht alles oder nichts an: Jedes Ergebnis hat einen eigenen `status`, gescheiterte Einträge fehlen.

```python
results = client.bulk_create("member-group-assignment", entries)
failed = [result for result in results if result.status >= 400]
```

### Änderungsanfragen

Mitglieder beantragen Änderungen an Bankdaten und manchen eigenen Feldern. Admins nehmen sie an oder lehnen sie ab:

```python
for request in client.change_requests.list():
    if request.get("field_name") == "iban":
        client.change_requests.accept(request)
```

### Mitgliedsausweise prüfen

Steht im Ausweis-Template `qr_code_content_type` auf `3`, enthält der QR-Code einen Prüf-Link. Gib einfach weiter, was der Scanner gelesen hat:

```python
result = client.passes.verify(scanned_text)
print(result["valid"], result["card"])
```

Ohne API-Schlüssel, etwa an einem öffentlichen Einlass, geht das mit `verify_pass(scanned_text)`. Admins des Vereins bekommen mit `client.passes.verify` zusätzlich den Ausweis mit dem Mitglied.

## Anmelden als Mitglied

Arbeitet dein Programm für eine Person, zum Beispiel eine App, meldet sie sich mit ihren Zugangsdaten an. Das Programm darf dann genau das, was die Person in easyVerein darf:

```python
from easyverein import TwoFactorRequiredError, get_user_token

try:
    token = get_user_token(club="TSV1", username="max@example.org", password=password)
except TwoFactorRequiredError:
    token = get_user_token(club="TSV1", username="max@example.org", password=password, two_factor_code=code)
```

Speichere nur das Token, nie das Passwort, zum Beispiel in einer Datei für `key_file`. Es wird wie ein API-Schlüssel erneuert. `client.me()` liefert dann das eigene Mitglied.

## Fehler behandeln

```python
from easyverein import NotFoundError, ValidationError

try:
    client.update("member", member_id, {"join_date": "morgen"})
except ValidationError as error:
    print(error.field_errors)
except NotFoundError:
    print("Dieses Mitglied gibt es nicht")
```

Alle Fehler der API sind ein `ApiError` mit `status`, `body` und der Meldung der API. Daneben gibt es `AuthenticationError`, `AccessDeniedError` und `RateLimitError`. Ist easyVerein nicht erreichbar oder antwortet nicht rechtzeitig, kommt die Exception von `httpx`.

## Schlüssel woanders speichern

Läuft dein Programm auf mehreren Servern, gehört der Schlüssel in eine Datenbank. Dafür gibst du statt `key_file` ein eigenes Objekt mit `load` und `update` an:

```python
class DatabaseKeyStore:
    def load(self) -> str:
        return read_key()

    def update(self, exchange) -> None:
        with database.transaction() as transaction:
            key = transaction.read_key_for_update()
            transaction.save_key(exchange(key))
```

Wichtig ist die Sperre beim Lesen: Nur ein Programm darf den Schlüssel gleichzeitig erneuern, der alte ist danach sofort ungültig.

Mit `Client(api_key=...)` wird der Schlüssel nie erneuert. Das passt für einmalige Skripte.

## Grenzen

- Die Typen für Filter, Eingaben und Antworten stammen aus der OpenAPI-Beschreibung von easyVerein und liegen in `easyverein.types`, zum Beispiel `Member`, `MemberFilter` oder `InvoiceCreate`. Willst du sie im Editor nutzen, gib sie an: `member: Member = client.get("member", 1)`.
- Das SDK arbeitet synchron. Für `asyncio` gibt es noch keine Variante.
- `timeout` gilt je Schritt einer Anfrage (Verbindung, Senden, Warten auf Daten), nicht für die ganze Anfrage.
- `changes` kann einen Eintrag zweimal liefern. Aktualisiere vorhandene Einträge, statt sie neu anzulegen.
- `changes` meldet keine gelöschten Einträge, dafür gibt es `deleted`. Endgültig gelöschte Einträge findet nur ein Abgleich aller IDs, siehe [Änderungen abholen](https://docs.easyverein.com/api/delta-sync#geloschte-eintrage).

## Entwickeln

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy && .venv/bin/pytest
```

`python scripts/generate_resources.py` erzeugt die Typen neu aus der [OpenAPI-Beschreibung](https://easyverein.com/api/v3.0/openapi.json). Eine GitHub Action macht das jeden Montag und schreibt die Änderungen der API in den [Changelog](https://github.com/SD-Software-Design-GmbH/easyverein-sdk-py/blob/main/CHANGELOG.md). Sind alle Prüfungen grün, landet das direkt auf `main`, sonst als Pull Request.

Zum Veröffentlichen die Version in `pyproject.toml` erhöhen, auf `main` committen und den passenden Tag pushen, zum Beispiel `v1.0.1`. Die Action prüft alles noch einmal und veröffentlicht das Paket auf PyPI.

---

[easyVerein](https://easyverein.com) ist ein Produkt der [SD Software-Design GmbH](https://software-design.de) · [MIT-Lizenz](https://github.com/SD-Software-Design-GmbH/easyverein-sdk-py/blob/main/LICENSE)
