"""Link model files from AutoDL's public mount without copying or downloading weights."""
import argparse
import json
from pathlib import Path

try:
    from .graphs import WEIGHTS
except ImportError:
    from graphs import WEIGHTS

PUBLIC_ROOTS = (Path("/.autodl"), Path("/root/autodl-pub"))


def public_file(path, roots=PUBLIC_ROOTS):
    real = path.resolve(strict=True)
    for root in roots:
        if root.is_dir() and root.resolve() in real.parents and real.is_file() and real.stat().st_size > 0:
            return real
    raise ValueError("Not an AutoDL public model file")


def link_models(models, mapping, roots=PUBLIC_ROOTS):
    if set(mapping) - set(WEIGHTS):
        raise ValueError("Unknown keys in public model mapping")
    planned, problems = [], []
    for key, (category, filename) in WEIGHTS.items():
        target = models / category / "short_drama_shared" / filename
        source = mapping.get(key)
        candidates = [Path(source)] if source else [target]
        if not source:
            categories = [category]
            if category == "text_encoders":
                categories.append("clip")
            if category == "diffusion_models":
                categories.append("unet")
            for alias in categories:
                candidates.extend((models / alias).rglob(filename))
        for candidate in candidates:
            try:
                real = public_file(candidate, roots)
            except (OSError, ValueError, RuntimeError):
                continue
            planned.append((target, real))
            break
        else:
            problems.append(f"{key} ({filename})")
    if problems:
        raise ValueError("Missing verified AutoDL public weight: " + ", ".join(problems))
    for target, real in planned:
        if target.is_file() and target.resolve() == real:
            continue
        if target.exists() or target.is_symlink():
            raise ValueError(f"Existing model alias conflicts: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(real)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("model_directory", type=Path)
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    link_models(args.model_directory, json.loads(args.mapping.read_bytes()) if args.mapping else {})
    print("All eight model files resolve to AutoDL public storage.")
