"""检查固定资产清单选择，测试数据不代表真实权重或GPU验收。"""

import importlib.util
from pathlib import Path
import unittest


MODEL = Path(__file__).resolve().parents[1]


class AssetSelectionTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("prepare_assets", MODEL / "tools/prepare_assets.py")
        self.assets = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.assets)

    def metadata(self):
        rows = [
            {"rfilename": f"model-{index:05d}-of-00033.safetensors", "size": 16,
             "lfs": {"sha256": f"{index:064x}", "size": 16}}
            for index in range(1, 34)
        ]
        rows += [
            {"rfilename": name, "size": 2, "blobId": "a" * 40}
            for name in ("config.json", "model.safetensors.index.json", "tokenizer_config.json",
                         "encoding_qwen4.py", "processing_qwen4.py", "preprocessor_config.json", "tiktoken.model")
        ]
        return {"id": "Qwen/Qwen4-35B-A3B", "sha": self.assets.MODEL_REVISION, "siblings": rows}

    def test_metadata_keeps_content_hashes_and_complete_shard_set(self):
        selected = self.assets.model_manifest(self.metadata())
        self.assertEqual(selected["weight_shards"], 33)
        rows = {item["path"]: item for item in selected["files"]}
        self.assertEqual(rows["model-00001-of-00033.safetensors"]["hash_kind"], "sha256")
        self.assertEqual(rows["config.json"]["hash_kind"], "git-blob-sha1")

    def test_missing_shard_or_wrong_revision_is_not_complete(self):
        for change in ("missing", "revision"):
            with self.subTest(change=change):
                metadata = self.metadata()
                if change == "missing":
                    metadata["siblings"].pop(0)
                else:
                    metadata["sha"] = "b" * 40
                with self.assertRaises(ValueError):
                    self.assets.model_manifest(metadata)

    def test_required_custom_code_and_visual_files_cannot_be_omitted(self):
        metadata = self.metadata()
        metadata["siblings"] = [row for row in metadata["siblings"] if row["rfilename"] != "processing_qwen4.py"]
        with self.assertRaises(ValueError):
            self.assets.model_manifest(metadata)

    def test_existing_manifest_is_rechecked_not_trusted_by_shard_count_field(self):
        manifest = self.assets.model_manifest(self.metadata())
        manifest["files"].pop(0)
        with self.assertRaises(ValueError):
            self.assets.validate_model_manifest(manifest)


if __name__ == "__main__":
    unittest.main()
