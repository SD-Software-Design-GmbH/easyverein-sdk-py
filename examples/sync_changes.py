from datetime import datetime
from pathlib import Path

from easyverein import Client, key_file

STATE_FILE = Path("last-sync.txt")

since = (
    datetime.fromisoformat(STATE_FILE.read_text().strip()) if STATE_FILE.exists() else datetime(2000, 1, 1)
)

with Client(key_store=key_file("easyverein.key")) as client:
    members = client.changes("member", since)
    contacts = client.changes("contact-details", since)

print(len(members.entries), "Mitglieder und", len(contacts.entries), "Kontakte haben sich geändert")
STATE_FILE.write_text(members.next_since.isoformat())
