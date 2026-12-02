from app.models.user import User


def test_unique_identity_indexes_exclude_legacy_null_fields() -> None:
    indexes = [index.document for index in User.Settings.indexes]

    assert indexes[0]["unique"] is True
    assert indexes[0]["partialFilterExpression"] == {"phone": {"$type": "string"}}
    assert indexes[1]["unique"] is True
    assert indexes[1]["partialFilterExpression"] == {"email": {"$type": "string"}}
