"""Image pipeline fixes B111-B114, and the output manifest's B109/B110."""

import os
import sys

import pytest
from PIL import Image

from sonne.core.config import Config
from sonne.processors.image_processor import ImageProcessor, _kmeans_centres
from sonne.utils.output_manifest import OutputManifest


def _transparent_png(path, size=(32, 32)):
    """A red square in the middle of a fully transparent (black-under-alpha) image."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            image.putpixel((x, y), (220, 40, 40, 255))
    image.save(path)
    return path


def _processor(tmp_path, **images):
    config = Config(base_dir=str(tmp_path))
    for key, value in images.items():
        config.set("images", key, value=value)
    paths = {"output": str(tmp_path / "out"), "cache": str(tmp_path / ".cache")}
    os.makedirs(paths["output"], exist_ok=True)
    return ImageProcessor(config, paths)


class TestTransparency:
    """B111: transparent areas became black boxes once dithered."""

    @pytest.mark.parametrize("method", ["bayer", "grayscale", "1bit", "color_median", "color_lab"])
    def test_transparent_pixels_stay_transparent(self, tmp_path, method):
        processor = _processor(tmp_path, dither_method=method)
        with Image.open(_transparent_png(tmp_path / "t.png")) as image:
            dithered = processor.dither(image.copy())
        assert dithered.mode == "RGBA"
        assert dithered.getchannel("A").getpixel((0, 0)) == 0
        assert dithered.getchannel("A").getpixel((16, 16)) == 255

    def test_opaque_images_are_unchanged(self, tmp_path):
        processor = _processor(tmp_path)
        dithered = processor.dither(Image.new("RGB", (8, 8), (90, 90, 90)))
        assert dithered.mode != "RGBA"

    def test_jpeg_variants_of_transparent_images_are_white(self, tmp_path):
        processor = _processor(tmp_path, formats=["jpg"], sizes=[32], dither=False)
        results = processor.process_image(str(_transparent_png(tmp_path / "t.png")))
        with Image.open(tmp_path / "out" / results["32_original"]["jpg"]) as jpeg:
            assert min(jpeg.convert("RGB").getpixel((0, 0))) > 240


class TestVariantCache:
    """B113: cached results lost their dithered pairs, and partial results were cached."""

    def test_cache_hit_registers_dithered_pairs(self, tmp_path, image_factory):
        source = image_factory(tmp_path / "p.jpg", size=(64, 64))
        first = _processor(tmp_path, dither=True, sizes=[32], formats=["webp"])
        first.process_image(str(source))
        first.save_cache()

        second = _processor(tmp_path, dither=True, sizes=[32], formats=["webp"])
        results = second.process_image(str(source))
        assert 32 in results
        assert second.dithered_images.pair_for("/assets/images/p_32_original.webp")

    def test_a_changed_output_is_a_miss(self, tmp_path, image_factory):
        source = image_factory(tmp_path / "p.jpg", size=(64, 64))
        processor = _processor(tmp_path, dither=False, sizes=[32], formats=["webp"])
        processor.process_image(str(source))
        written = tmp_path / "out" / "assets" / "images" / "p_32_original.webp"
        written.write_bytes(b"not an image, and a different size")
        processor.process_image(str(source))
        with Image.open(written) as image:
            assert image.width == 32

    def test_incomplete_results_are_not_cached(self, tmp_path, image_factory):
        source = image_factory(tmp_path / "p.jpg", size=(64, 64))
        processor = _processor(tmp_path, dither=False, sizes=[32], formats=["webp", "nope"])
        processor.process_image(str(source))
        assert not any(str(key).startswith("v4:") for key in processor.cache)


class TestSharedStems:
    """B112: a.jpg and a.png in static/images both dithered to dithered/a.png."""

    def test_each_image_gets_its_own_dithered_copy(self, site_factory, builder, image_factory):
        site = site_factory("minimal")
        images = site / "static" / "images"
        image_factory(images / "a.jpg", color=(250, 250, 250))
        image_factory(images / "a.png", color=(5, 5, 5))
        image_factory(images / "b.png")
        _, out = builder(site, {("images", "dither"): True})
        dithered = out / "images" / "dithered"
        assert (dithered / "a-jpg.png").exists()
        assert (dithered / "a-png.png").exists()
        assert (dithered / "b.png").exists()


class TestLabPalette:
    """B114: color_lab needed an N x k x 3 array, and failed when k exceeded the pixels."""

    def test_more_colours_than_pixels(self):
        import numpy as np

        centres = _kmeans_centres(np.zeros((3, 3)), 16)
        assert len(centres) == 3

    def test_large_input_is_sampled(self):
        import numpy as np

        pixels = np.random.default_rng(0).random((200_000, 3)) * 100
        assert _kmeans_centres(pixels, 64).shape == (64, 3)


class TestManifestKeepsWhatThisBuildWrote:
    def test_a_static_file_where_a_page_was_is_kept(self, site_factory, builder):
        """B109: the static copy's file was removed as the old page's leftover."""
        site = site_factory("minimal")
        _, out = builder(site)
        assert (out / "about" / "index.html").exists()
        (site / "content" / "about.md").unlink()
        static_about = site / "static" / "about" / "index.html"
        static_about.parent.mkdir(parents=True)
        static_about.write_text("<p>static about</p>", encoding="utf-8")
        _, out = builder(site)
        assert (out / "about" / "index.html").read_text("utf-8") == "<p>static about</p>"

    def test_names_differing_in_case_are_one_file(self, tmp_path):
        """B110: on Windows/macOS, removing "About/index.html" deleted "about/index.html"."""
        out, cache = tmp_path / "out", tmp_path / ".cache"
        (out / "About").mkdir(parents=True)
        first = OutputManifest(str(out), str(cache))
        first.record(str(out / "About" / "index.html"))
        first.remove_stale()

        second = OutputManifest(str(out), str(cache))
        page = out / "about" / "index.html"
        if sys.platform == "linux":
            page.parent.mkdir()
        page.write_text("new", encoding="utf-8")
        second.record(str(page))
        assert second.remove_stale() == []
