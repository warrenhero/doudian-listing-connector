from scripts.prep import catalog_fields
from scripts.common import config
from tests.fakes import FakeRepo, TABLE_COLUMNS

def test_ensure_fields_creates_missing_and_is_idempotent():
    repo = FakeRepo(columns=TABLE_COLUMNS)
    created, warnings = catalog_fields.ensure_product_fields(repo, config.load_mapping())
    assert created == {"目标店铺": "created", "规则快照指纹": "created", "资料版本号": "created", "运费模板ID": "created"}
    again, _ = catalog_fields.ensure_product_fields(repo, config.load_mapping())
    assert again == {k: "exists" for k in created}
    names = [f["name"] for f in repo.list_fields("products")]
    assert "资料版本号" in names and "目标店铺" in names

def test_bump_version_increments_and_sets_fingerprint():
    repo = FakeRepo(products=[{"record_id": "recP", "资料版本号": 2}], columns=TABLE_COLUMNS)
    v = catalog_fields.bump_version(repo, "recP", fingerprint="sha256:abc", updates={"阻塞原因": ""})
    assert v == 3
    row = repo.get_record("products", "recP")
    assert row["资料版本号"] == 3 and row["规则快照指纹"] == "sha256:abc"
    assert catalog_fields.bump_version(repo, "recP") == 4
