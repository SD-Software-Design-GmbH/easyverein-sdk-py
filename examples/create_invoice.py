from pathlib import Path

from easyverein import Client, key_file

with Client(key_store=key_file("easyverein.key")) as client:
    contact = client.list("contact-details", filters={"search": "Mustermann"}, fields=["id"])[0]
    invoice = client.invoices.create(
        kind="revenue",
        contact=contact,
        description="Mitgliedsbeitrag 2027",
        items=[
            {"title": "Mitgliedsbeitrag", "quantity": 1, "unit_price": 60},
            {"title": "Trikot", "quantity": 2, "unit_price": 19.5},
        ],
        pdf=Path("rechnung.pdf"),
    )
    print("Entwurf", invoice["id"], "über", invoice["total_price"], "Euro")
