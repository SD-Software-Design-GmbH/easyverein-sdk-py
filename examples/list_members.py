from easyverein import Client, key_file

with Client(key_store=key_file("easyverein.key")) as client:
    members = client.list(
        "member",
        filters={"is_application": False, "has_left": False},
        fields=["membership_number", "join_date", {"contact_details": ["name", "primary_email"]}],
    )

for member in sorted(members, key=lambda entry: entry["contact_details"]["name"]):
    contact = member["contact_details"]
    print(f"{member['membership_number']:>8}  {contact['name']:<30}  {contact['primary_email']}")
