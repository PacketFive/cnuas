"""Golden-image builder subcommand group (Phase 6.2d)."""

from cnuas_tools.image.builder import ImageBuilder, ImageBuildError, ImageBuildResult
from cnuas_tools.image.manifest import ComponentRecord, read_manifest, verify_image
from cnuas_tools.image.recipe import Recipe, default_recipe_path, load_recipe

__all__ = [
    "ComponentRecord",
    "ImageBuildError",
    "ImageBuildResult",
    "ImageBuilder",
    "Recipe",
    "default_recipe_path",
    "load_recipe",
    "read_manifest",
    "verify_image",
]
