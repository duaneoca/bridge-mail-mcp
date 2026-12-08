from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[2]


def test_packaged_schema_matches_shared_schema() -> None:
    shared = SERVER_ROOT.parent / "shared" / "settings.schema.json"
    packaged = SERVER_ROOT / "src" / "bridge_mail_mcp" / "settings.schema.json"
    assert packaged.read_bytes() == shared.read_bytes(), (
        "Copy shared/settings.schema.json into server/src/bridge_mail_mcp/ after changing it."
    )


def test_packaged_activity_schema_matches_shared_schema() -> None:
    shared = SERVER_ROOT.parent / "shared" / "activity.sql"
    packaged = SERVER_ROOT / "src" / "bridge_mail_mcp" / "activity.sql"
    assert packaged.read_bytes() == shared.read_bytes(), (
        "Copy shared/activity.sql into server/src/bridge_mail_mcp/ after changing it."
    )
