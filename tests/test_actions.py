"""The generated screens never show an internal name or point to a field that does not exist."""

import cauce.urls  # noqa: F401
from core.actions import CHOICES, OWN_SCREEN, SHOW, actions_for, describe_input
from core.api import COMMANDS, RESOURCES
from core.permissions import ALL_CAPS


def inputs(fields):
    for f in fields:
        yield f
        yield from inputs(f.get("fields", []))


def test_every_action_is_described():
    on = {p for p, c in COMMANDS.items() if c["on"]}
    assert on == set(SHOW) | OWN_SCREEN and not set(SHOW) & OWN_SCREEN
    for resource, actions in actions_for(ALL_CAPS).items():
        res = RESOURCES[resource]
        shown = set(res.fields.split()) | {"id", "version"}
        for a in actions:
            assert a["label"] and a["effect"].endswith("."), a["path"]
            assert set(a["when"]) <= shown, (a["path"], a["when"], sorted(shown))
            for key, values in a["when"].items():
                known = dict(res.model._meta.get_field(key).choices or {})
                if isinstance(values, str):
                    assert set(values.split()) <= set(known), (a["path"], values, list(known))
            for f in inputs(a["fields"]):
                assert f["label"] and " " in f["label"] + " ", (a["path"], f)
                assert f["type"] != "ref" or f["resource"], (a["path"], f)
                assert f["type"] != "choice" or all(
                    c["label"] != c["value"] or c["value"] not in CHOICES for c in f["choices"]
                )


def test_input_labels_are_spanish():
    from core.actions import LABELS

    missing = {
        f["key"]
        for c in COMMANDS.values()
        if c["on"] and c["body"]
        for f in inputs([describe_input(n, x) for n, x in c["body"]().fields.items()])
    } - set(LABELS)
    assert missing <= {"allow", "columns", "facts", "id"}, missing
