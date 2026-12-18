from easyverein import Client, ValidationError, key_file

with Client(key_store=key_file("easyverein.key")) as client:
    try:
        member = client.members.create(
            {"first_name": "Erika", "family_name": "Mustermann", "private_email": "erika@example.org"},
            email_or_user_name="erika@example.org",
            join_date="2027-01-01",
        )
    except ValidationError as error:
        raise SystemExit(f"easyVerein hat das Mitglied abgelehnt: {error.field_errors or error}") from error

    groups = client.list("member-group", filters={"name": "Jugend"}, fields=["id"])
    if groups:
        client.members.add_to_group(member, groups[0], "2027-01-01")
    print("Angelegt:", member["id"])
