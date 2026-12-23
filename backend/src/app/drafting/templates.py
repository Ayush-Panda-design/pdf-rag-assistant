"""The document formats an officer can choose from, in the order the website lists them. To add
one, write a module with the same names as these and list it here."""

from typing import Any

from app.drafting import show_cause, show_cause_rules, show_cause_set_aside, speaking_order

TEMPLATES: dict[str, Any] = {
    module.TEMPLATE_ID: module
    for module in (show_cause, show_cause_rules, show_cause_set_aside, speaking_order)
}
# Every fact the model may be asked for. All are kept, whichever format the draft starts with, so
# that changing the format later loses nothing and needs no new reading.
EXTRACT_SPECS = {
    spec.name: spec for module in TEMPLATES.values() for spec in module.FIELDS if spec.extract
}
# The deponent's details an officer can save for the next draft, from whichever format has them.
PROFILE_SPECS = {
    spec.name: spec for module in TEMPLATES.values() for spec in module.FIELDS if spec.profile
}
