# Changelog

## API changes

Changes of the easyVerein API, taken from the [API changelog](https://docs.easyverein.com/api/changelog). The types follow each of them.

### 2026-12-17

- `pass-template`: **New:** GET/POST/PATCH: Added the field `qr_code_content_type` (default `1`): what the QR code of the wallet passes of the template holds. `1` the link to the profile of the member (as before), `2` the membership number (no QR code if the member has none or may not hold the pass anymore), `3` a signed link to a public page (`/public/<org>/passes/verify/<token>/`) that shows anyone who scans it whether the pass is genuine and valid, without login. The link cannot be forged; the pass shows as invalid from the resignation date of the member on, before the join date (a member without join date counts as joined) and once the template no longer uses `3` (the old codes then still show the pass, as invalid). The pass of an application, of a member in the wastebasket or a deleted pass is not found anymore, the page then says the pass is invalid (status `404`). Only used for wallet passes. Members also read it for the templates of their own passes. Not in v2.0. See https://docs.easyverein.com/api/wallet-passes.
- `pass`: **New:** GET: Added the field `qr_code` (only for the owner of the pass, else `null`): what the QR code of the wallet pass holds, as `qr_code_content_type` of its template sets it: the link to the profile of the member, the membership number or the signed check link. Empty if the pass has no QR code, `null` for passes that are no wallet passes. See https://docs.easyverein.com/api/wallet-passes.
- `pass`: **New:** GET: Added the field `qr_code_content_type`: what kind of content `qr_code` holds, the `qr_code_content_type` of the template (`1` profile link, `2` membership number, `3` signed check link); `null` for passes that are no wallet passes.
- `pass`: **New:** GET `pass/verify/<token>`, without login: checks the signed link of the QR code of a wallet pass (`qr_code_content_type` `3`), the same check as its public page, for scanners in apps and the member area. `<token>` is the last part of the link (`/public/<org>/passes/verify/<token>/`). Returns `valid` (`false` from the resignation date of the member on, before the join date and once the template no longer uses `qr_code_content_type` `3`; blocked members stay valid) and `card`, what the pass shows: `name`, `organization_name`, `logo_url`, `color`, `text_color`, `label_color` and `fields` (`[{"label", "value"}]`; from the resignation date on led by the status "Ausgetreten"). Admins who may read the passes of the organization of the pass also get `pass` (supports `query`, e.g. `query={id,member}`). A forged token, a deleted pass and the pass of an application or of a member in the wastebasket answer `404`. See https://docs.easyverein.com/api/wallet-passes.
- `event`: **New:** GET: Added the read-only field `own_participation_state`, the state of the requesting user's own participation in the event (`0` not coming, `1` coming, `2` maybe, `3` invited, `4` participated, `5` not participated) or `null` without an own participation. Companions and participations in the waste basket are not taken into account. Available for admins and members.
- `event`: **New:** GET: Added the filters `own_participation_state`, `own_participation_state__in` and `own_participation_state__isnull` (`true` for events without an own participation).
- `event`: **New:** GET: Made the field `participation_state_information` available for normal members (chairman could already see it).

### 2026-12-16

- `news-post`: GET/POST/PATCH/DELETE: Answer `403`, or `404` for a single news post, while the organization switched the news off in the module settings (on by default).
- `organization`: **New:** GET/PATCH: Added the field `module_news_enabled` (boolean, default `true`, also in v2.0, read-only in v1.7), which switches the news of the organization on or off. Only admins with write permission for the account settings may change it. In v3.0 members can read it.

### 2026-12-15

- `member`: **New:** GET `additional-info`: Added the field `uses_mobile_app` (whether the member currently has an active session in the easyVerein app).
- `organization-settings`: **New:** GET: New read-only field `enable_receipt_ocr` (boolean, default `true`). Defines whether Ducky reads uploaded receipts and prefills the receipt form for the organization.
