import json
from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / "examples" / "sd15-lora-ab.json"


class AbWorkflowTests(unittest.TestCase):
    def test_three_lora_variants_share_sampling_conditions(self):
        self.assertTrue(WORKFLOW.is_file(), "The SD 1.5 demo must be available as an importable workflow")
        graph = json.loads(WORKFLOW.read_text(encoding="utf-8"))
        nodes = {node["id"]: node for node in graph["nodes"]}
        links = {link[0]: link for link in graph["links"]}

        def source(node, port):
            index, slot = next((index, item) for index, item in enumerate(node["inputs"]) if item["name"] == port)
            link_id, upstream_id, upstream_port, target_id, target_port, kind = links[slot["link"]]
            upstream = nodes[upstream_id]
            self.assertEqual((target_id, target_port, kind), (node["id"], index, slot["type"]))
            self.assertIn(link_id, upstream["outputs"][upstream_port]["links"])
            return upstream, upstream_port

        outputs = sorted((node for node in nodes.values() if node["type"] == "SaveImage"),
                         key=lambda node: node["widgets_values"][0])
        self.assertEqual([node["widgets_values"][0] for node in outputs], [
            "heiyao-lora-ab/A-base", "heiyao-lora-ab/B-character", "heiyao-lora-ab/C-character-style",
        ])
        common = set()
        for output, enabled in zip(outputs, [(False, False), (True, False), (True, True)], strict=True):
            decoder, _ = source(output, "images")
            sampler, _ = source(decoder, "samples")
            loader, model_port = source(sampler, "model")
            encoder, _ = source(sampler, "positive")
            checkpoint, checkpoint_model = source(loader, "model")
            scene, slots = loader["widgets_values"]
            rows = json.loads(slots)

            self.assertEqual(loader["type"], "PersonalLoRALoader")
            self.assertEqual(sampler["widgets_values"], [274829741, "fixed", 20, 7, "euler", "normal", 1])
            self.assertEqual([row["enabled"] for row in rows], list(enabled))
            self.assertEqual([(row["name"], row["strength"], row["inject"]) for row in rows], [
                ("dog_20230627135046-000018.safetensors", 0.8, True),
                ("fladdict-watercolor-sd-1-5.safetensors", 0.65, True),
            ])
            self.assertEqual([row["overrides"][row["name"]] for row in rows], ["dog", "watercolor painting"])
            self.assertEqual(source(encoder, "text"), (loader, 2))
            self.assertEqual(source(encoder, "clip"), (loader, 1))
            self.assertEqual((model_port, checkpoint_model), (0, 0))
            self.assertEqual(source(loader, "clip"), (checkpoint, 1))
            self.assertEqual(source(decoder, "vae"), (checkpoint, 2))
            latent, _ = source(sampler, "latent_image")
            negative, _ = source(sampler, "negative")
            self.assertEqual(checkpoint["widgets_values"], ["v1-5-pruned-emaonly-fp16.safetensors"])
            self.assertEqual(latent["widgets_values"], [512, 512, 1])
            common.add((checkpoint["id"], latent["id"], negative["id"], scene))
        self.assertEqual(len(common), 1)
