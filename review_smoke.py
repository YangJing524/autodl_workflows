"""A no-GPU sample for the image review. Uses public rules only."""
import importlib.util
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent


def main():
    # Works even when the GitHub repository's directory name contains dashes.
    spec = importlib.util.spec_from_file_location("autodl_workflows", ROOT / "__init__.py",
                                                 submodule_search_locations=[str(ROOT)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["autodl_workflows"] = module
    spec.loader.exec_module(module)
    from autodl_workflows.graphs import image_graph, video_graph
    from autodl_workflows.vault import load_rules, prepare
    from autodl_workflows.api import create_app

    with TemporaryDirectory() as folder:
        path = Path(folder)
        vault = path / "vault"
        prepare(vault, ROOT / "public_demo_rules.json")
        key, bundle = vault / "workflow-rules.key", vault / "workflow-rules.bin"
        rules = load_rules(bundle, key)
        image, output = image_graph({"size": "portrait", "asset_type": "character", "prompt": "A test portrait",
                                     "seed": 1}, rules["default_style"], rules, "review")
        video, video_output = video_graph(
            {"prompt": "A locked-off test shot.", "resolution": "480p", "aspect": "portrait", "duration": 5,
             "seed": 2, "reference_images": [], "reference_audio": []}, None, rules, "review")
        assert image[output]["class_type"] == "SaveImage"
        assert video[video_output]["class_type"] == "SaveVideo"
        app = create_app(start_worker=False)
        schema = app.openapi()
        assert {"/v1/images", "/v1/videos"}.issubset(schema["paths"])
        print(json.dumps({"image_nodes": len(image), "video_nodes": len(video), "review": "passed"}))


if __name__ == "__main__":
    main()
