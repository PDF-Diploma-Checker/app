import pymupdf as fitz  # PyMuPDF
from typing import List
import re
import logging

from analysis.extraction.raw_extraction.bare_struct import (
    DocumentData,
    PageData,
    ImageInfo,
)

logger = logging.getLogger(__name__)

VECTOR_RENDER_ZOOM = fitz.Matrix(3, 3)      # 216 DPI: at the default 72 DPI the vision model misreads the small print of a chart

CAPTION_START = re.compile(
    r"(?i)^(?:rys(?:unek)?\.?|fot\.?|ilustracja|wykres|rycina|schemat|diagram|grafika|figure|fig\.?|photo|img|image|schema|chart|plot)"
    r"\s*(?:\d+|(?-i:[A-Z])(?![^\W\d_]))(?:\.\d+)*\.?"
)

def get_raster_figure_numbers(document_data: DocumentData) -> List[str]:
    if not document_data or not getattr(document_data, "pages", None):
        return []

    number_pattern = re.compile(
        r"(?i)\b(rys(?:unek)?\.?|fig(?:ure)?\.?|wykres|fot(?:o)?\.?|photo|image)\s*(\d+(?:\.\d+)*)"
    )

    raster_numbers: List[str] = []      # labels as printed: "Rysunek 1" and "Wykres 1" are different figures
    seen = set()

    for page in document_data.pages:
        for img in getattr(page, "images", []):
            if str(getattr(img, "image_type", "")).lower().strip() != "raster":
                continue

            description = str(getattr(img, "description", "") or "")
            if not description:
                continue

            match = number_pattern.search(description)
            if not match:
                continue

            label = f"{match.group(1)} {match.group(2)}"
            if label.lower() not in seen:
                seen.add(label.lower())
                raster_numbers.append(label)

    return raster_numbers


def find_image_description(image_bbox, text_blocks, priority_side=None):
    x0, y0, x1, y1 = image_bbox
    img_keywords = (
        "rysunek", "rys.", "fot.", "ilustracja", "wykres", "rycina",
        "schemat", "diagram", "grafika", "figure", "fig.", "photo",
        "img", "image", "schema", "chart", "plot"
    )

    candidates = {"above": [], "below": []}

    # PDF extraction can combine adjacent captions into one text block. Their
    # individual line boxes preserve which chart each caption belongs to.
    for block, line in ((block, line) for block in text_blocks for line in block.lines):
        bx0, by0, bx1, by1 = line.bbox

        overlap = min(x1, bx1) - max(x0, bx0)
        if overlap <= 0 or overlap < min(x1 - x0, bx1 - bx0) * 0.25:
            continue
        is_close_above = -2 <= y0 - by1 < 40 or -2 <= y0 - block.bbox[3] < 40
        is_close_below = -2 <= by0 - y1 < 40 or -2 <= block.bbox[1] - y1 < 40

        if is_close_above or is_close_below:
            full_text = " ".join(
                span.text for span in line.spans
            ).strip()
            if not full_text:
                continue

            side = "above" if is_close_above else "below"
            sizes = [sp.size for sp in line.spans if sp.text.strip()]
            block_size = max(set(sizes), key=sizes.count) if sizes else None
            candidates[side].append((by0, by1, full_text, block_size))

    candidates["above"].sort(key=lambda item: item[0])
    candidates["below"].sort(key=lambda item: item[0])

    primary = priority_side if priority_side else "below"
    secondary = "above" if primary == "below" else "below"

    def build_full_caption(block_list, side):
        if not block_list:
            return ""
        starts = []
        for idx, (_, _, text, _) in enumerate(block_list):
            match = CAPTION_START.match(text)
            if match and not re.match(r"(?:przedstawia|pokazuje|ilustruje|prezentuje|shows|illustrates|presents)\b", text[match.end():].lstrip(" .:-–—"), re.I):
                starts.append(idx)
        if not starts:
            return ""
        start_idx = min(starts, key=lambda idx: abs((block_list[idx][1] - y0) if side == "above" else (block_list[idx][0] - y1)))

        caption_parts = [block_list[start_idx][2]]
        last_by1 = block_list[start_idx][1]
        caption_size = block_list[start_idx][3]

        for idx in range(start_idx + 1, len(block_list)):
            curr_by0, curr_by1, text, curr_size = block_list[idx]
            if (curr_by0 - last_by1) < 18:
                if text.lower().startswith(img_keywords):
                    break 
                if (
                    caption_size is not None
                    and curr_size is not None
                    and abs(curr_size - caption_size) > 0.5
                ):
                    break
                caption_parts.append(text)
                last_by1 = curr_by1
            else:
                break

        return " ".join(" ".join(caption_parts).split())

    caption_primary = build_full_caption(candidates[primary], primary)
    if caption_primary:
        return caption_primary, primary

    caption_secondary = build_full_caption(candidates[secondary], secondary)
    if caption_secondary:
        return caption_secondary, secondary

    return "", priority_side

def _only_bitmap(page, bbox, images):
    """The raster image which is all that an included PDF holds (a screenshot saved as PDF), or None."""
    for image in images:
        if image.image_type != "raster":
            continue
        raster = fitz.Rect(image.bbox)
        if (bbox & raster).get_area() <= 0.95 * max(bbox.get_area(), raster.get_area()):
            continue
        inside = bbox + (-1, -1, 1, 1)
        if page.get_text("text", clip=bbox).strip() or any(inside.contains(d["rect"]) for d in page.get_drawings()):
            return None
        return image
    return None


def extract_embedded_pdf_figures(page, page_index, cur_page, priority_side=None, placements=()):
    """Recognize captioned PDF Forms using their transformed invocation bounds.

    The content parser supplies nested and reused Form placements. Larger wrappers
    win over their components, while imported full pages remain ordinary pages.
    """
    regions = []
    for invocation, (xref, raw_bbox) in enumerate(sorted(placements, key=lambda item: item[1].get_area(), reverse=True)):
        bbox = fitz.Rect(raw_bbox)
        if bbox.is_empty or not bbox.is_valid or min(bbox.width, bbox.height) < 20:
            continue
        if bbox.get_area() > page.rect.get_area() * 0.85:
            continue
        description, side = find_image_description(tuple(bbox), cur_page.text_blocks, priority_side)
        if not description:
            continue
        if any((bbox & previous).get_area() > min(bbox.get_area(), previous.get_area()) * 0.95 for previous in regions):
            continue
        bitmap = _only_bitmap(page, bbox, cur_page.images)
        if bitmap is not None:      # already listed as that raster image
            bitmap.description = bitmap.description or description
            regions.append(bbox)
            continue
        try:
            pix = page.get_pixmap(clip=bbox, matrix=VECTOR_RENDER_ZOOM)
            path = f"images/p{page_index}_pdf_{xref}_{invocation}.png"
            pix.save(path)
        except (RuntimeError, ValueError, OSError):
            logger.exception("Could not render embedded PDF figure on page %s", page_index)
            continue
        cur_page.images.append(ImageInfo(path=path, bbox=tuple(bbox), width=pix.width,
                                         height=pix.height, image_type="vector", description=description))
        regions.append(bbox)
        if priority_side is None:
            priority_side = side
    return priority_side


def merge_fragment_images(
    page: fitz.Page, cur_page: PageData, min_overlap: float = 0.2, pad: float = 5.0
) -> None:
    """
    Merges small raster fragments (e.g. nodes of a diagram stored as separate bitmaps)
    into the bigger image they overlap. The container's bbox becomes the union of both
    boxes and the container is re-rendered, so nothing sticking out of the original
    clip is cut off. Fragment files are removed; the caption of a fragment is inherited
    if the container has none.
    """
    import os

    def area(b):
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])

    def inter(a, b):
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0.0, w) * max(0.0, h)

    changed = True
    while changed and len(cur_page.images) > 1:
        changed = False
        images = cur_page.images
        for i, small in enumerate(images):
            a_small = area(small.bbox)
            if a_small <= 0 or small.image_type != "raster":
                continue
            for j, big in enumerate(images):
                if i == j or area(big.bbox) <= a_small * 1.05:
                    continue
                if inter(small.bbox, big.bbox) / a_small < min_overlap:
                    continue

                union = fitz.Rect(big.bbox) | fitz.Rect(small.bbox)
                clip = (union + (-pad, -pad, pad, pad)) & page.rect if big.image_type == "vector" else union
                try:
                    if big.image_type == "vector":
                        pix = page.get_pixmap(clip=clip, matrix=VECTOR_RENDER_ZOOM)
                        pix.save(big.path)
                        big.width, big.height = pix.width, pix.height
                    big.bbox = (union.x0, union.y0, union.x1, union.y1)
                except Exception as e:
                    logger.error(f"Failed to re-render merged image {big.path}: {e}")
                    continue

                if not big.description and small.description:
                    big.description = small.description
                try:
                    if small.path and os.path.isfile(small.path):
                        os.remove(small.path)
                except OSError as e:
                    logger.warning(f"Could not remove {small.path}: {e}")
                del cur_page.images[i]
                changed = True
                break
            if changed:
                break


FIGURE_TO_BOX_AREA = 4


def _box_of_figure(figure, table_bbox, tables):
    """True when a table without a caption lies inside a figure many times its size: a flowchart's box with two lines of
    text in it reads as a small table, and the figure would be dropped for it."""
    table_rect = fitz.Rect(table_bbox)
    table = next((table for table in tables if fitz.Rect(table.bbox) == table_rect), None)
    if table is None or table.description:
        return False
    return (fitz.Rect(figure) + (-1, -1, 1, 1)).contains(table_rect) and \
        figure.width * figure.height >= FIGURE_TO_BOX_AREA * table_rect.width * table_rect.height


def _expand_bbox_with_chart_labels(bbox, cur_page, content_width):
    """The box of a chart grown by the short texts around it (axis numbers, axis title, legend), up to its caption."""
    # The figure ends where its caption starts: a short further line of the caption does not start with
    # "Rys." and would be taken for a label, pulling the whole caption into the figure.
    caption_top = min(
        (
            line.bbox[1]
            for t_block in cur_page.text_blocks
            for line in t_block.lines
            if line.bbox[1] >= bbox.y1 - 2
            and line.bbox[0] < bbox.x1 and line.bbox[2] > bbox.x0
            and CAPTION_START.match(" ".join(s.text for s in line.spans).strip())
        ),
        default=None,
    )
    changed_text = True
    while changed_text:
        changed_text = False
        search_area = bbox + (-35, -5, 35, 20)
        new_bbox = bbox

        for t_block in cur_page.text_blocks:
            for line in t_block.lines:
                t_rect = fitz.Rect(line.bbox)
                if search_area.intersects(t_rect) and not bbox.contains(t_rect):
                    if t_rect.width > content_width * 0.40:
                        continue

                    if caption_top is not None and t_rect.y0 >= caption_top - 1:
                        continue

                    line_text = " ".join([s.text for s in line.spans]).strip()

                    if line_text.lower().startswith(
                        (
                            "rys",
                            "tab",
                            "fot",
                            "wykres",
                            "schemat",
                            "figure",
                            "fig",
                        )
                    ):
                        continue

                    if line_text.endswith(".") and t_rect.y1 <= bbox.y0 + 20:
                        continue

                    new_bbox = new_bbox | t_rect
                    changed_text = True
        bbox = new_bbox

    bbox = bbox + (-5, -5, 5, 5)
    if caption_top is not None:
        bbox.y1 = min(bbox.y1, caption_top)
    return bbox


STACKED_CHARTS_MAX_GAP = 20# heuristically adjusted typical max distance between two charts of one figure with their labels included


def _find_charts_detected_as_tables(cur_page, content_width):
    """
    Finds charts that were detected as tables. A table is treated as a chart when it has no table caption
    and there is a figure caption right below it. If two charts share one caption, both are returned.
    """
    taken = {image.description for image in cur_page.images if image.description}
    charts = []
    uncaptioned = [table for table in cur_page.tables if not table.description]
    for table in sorted(uncaptioned, key=lambda table: table.bbox[1], reverse=True):
        box = _expand_bbox_with_chart_labels(fitz.Rect(table.bbox), cur_page, content_width)
        description, side = find_image_description(tuple(box), cur_page.text_blocks, "below")
        has_caption = bool(description) and side == "below" and description not in taken
        is_upper_part = any(
            lower.y0 - box.y1 <= STACKED_CHARTS_MAX_GAP and min(box.x1, lower.x1) > max(box.x0, lower.x0)
            for _, lower in charts
        )
        if has_caption or is_upper_part:
            charts.append((fitz.Rect(table.bbox), box))
    return [table_box for table_box, _ in charts]


def extract_vector_graphics(
    page: fitz.Page,
    drawings: list,
    page_index: int,
    table_bboxes: list,
    cur_page: PageData,
    priority_side=None,
) -> str:
    """
    Extracts vector graphics from a PDF page, merges adjacent shapes, and saves them as images.

    Args:
        page (fitz.Page): The PDF page.
        drawings (list): A list of raw vector drawings from the page.
        page_index (int): The index of the current page, used for generating image filenames.
        table_bboxes (list): A list of table bounding boxes to avoid extracting table borders.
        cur_page (PageData): The data object for the current page where image metadata is appended.
        priority_side (str, optional): The preferred side (above/below) to look for descriptions.


    Returns:
        return priority_side(str)
    """
    if not drawings:
        return priority_side

    content_width = (
        cur_page.width
        - cur_page.margins.get("left", 0)
        - cur_page.margins.get("right", 0)
    )
    if content_width <= 50:
        content_width = page.rect.width * 0.8

    charts = _find_charts_detected_as_tables(cur_page, content_width)
    table_bboxes = [t_bbox for t_bbox in table_bboxes if t_bbox not in charts]

    vector_bboxes = []
    for d in drawings:
        color = d.get("color")
        fill = d.get("fill")

        if color is None and fill is None:
            continue
        if (color is None or (len(color) in (1, 3) and min(color) >= 0.98)) and (
            fill is None or (len(fill) in (1, 3) and min(fill) >= 0.98)
        ):
            continue

        rect = fitz.Rect(d["rect"])
        if max(rect.width, rect.height) <= 2:
            continue

        is_orthogonal = True
        is_rect_only = True
        for item in d.get("items", []):
            if item[0] == "l":
                is_rect_only = False
                p1, p2 = item[1], item[2]
                if abs(p1.x - p2.x) > 2 and abs(p1.y - p2.y) > 2:
                    is_orthogonal = False
                    break
            elif item[0] in ("c", "q"):
                is_rect_only = False
                is_orthogonal = False
                break
            elif item[0] != "re":
                is_rect_only = False

        is_inside_table = False
        for t_bbox in table_bboxes:
            expanded_t_bbox = t_bbox + (-10, -10, 10, 10)
            intersect = rect & expanded_t_bbox
            if intersect.is_valid and not intersect.is_empty:
                if (intersect.width * intersect.height) / (
                    rect.width * rect.height + 0.001
                ) > 0.8:
                    is_inside_table = True
                    break

        if is_inside_table and is_orthogonal:
            continue

        has_dark_stroke = False
        if color is not None:
            if len(color) in (1, 3) and sum(color) / len(color) <= 0.85:
                has_dark_stroke = True
            elif len(color) == 4 and max(color) >= 0.15:
                has_dark_stroke = True

        has_dark_fill = False
        if fill is not None:
            if len(fill) in (1, 3) and sum(fill) / len(fill) <= 0.85:
                has_dark_fill = True
            elif len(fill) == 4 and max(fill) >= 0.15:
                has_dark_fill = True

        is_pale_shape = not has_dark_stroke and not has_dark_fill

        if is_pale_shape and is_rect_only:
            continue

        is_text_formatting = False
        lines_inside = 0
        expanded_rect = rect + (-5, -5, 5, 5)
        for text_block in cur_page.text_blocks:
            for line in text_block.lines:
                t_rect = fitz.Rect(line.bbox)
                if expanded_rect.intersects(t_rect):
                    lines_inside += 1

                    if (
                        rect.height <= 3
                        and rect.x0 >= t_rect.x0 - 5
                        and rect.x1 <= t_rect.x1 + 5
                    ):
                        is_text_formatting = True

                    # a highlight over a part of a line: joined with a nearby figure it would swallow the caption
                    if (
                        rect.height <= t_rect.height * 1.5
                        and rect.x0 >= t_rect.x0 - 5
                        and rect.x1 <= t_rect.x1 + 5
                        and t_rect.y0 <= (rect.y0 + rect.y1) / 2 <= t_rect.y1
                    ):
                        is_text_formatting = True

        if lines_inside > 0:
            if is_pale_shape:
                is_text_formatting = True
            elif rect.height <= 5 and rect.width < 150:
                is_text_formatting = True
        elif is_pale_shape and is_rect_only:
            is_text_formatting = True

        if not is_text_formatting:
            vector_bboxes.append(rect)

    merged_bboxes = vector_bboxes.copy()
    changed = True

    while changed:
        changed = False
        new_merged = []

        while len(merged_bboxes) > 0:
            current = merged_bboxes.pop(0)
            expanded_current = current + (-80, -80, 80, 80)

            i = 0
            while i < len(merged_bboxes):
                if expanded_current.intersects(merged_bboxes[i]):
                    current = current | merged_bboxes[i]
                    expanded_current = current + (-80, -80, 80, 80)
                    merged_bboxes.pop(i)
                    changed = True
                else:
                    i += 1
            new_merged.append(current)
        merged_bboxes = new_merged


    min_physical_width = 40
    min_physical_width = 20

    for i in range(len(merged_bboxes)):
        bbox = merged_bboxes[i]

        if bbox.width > min_physical_width and bbox.height > min_physical_width:
            merged_bboxes[i] = _expand_bbox_with_chart_labels(bbox, cur_page, content_width)

    for i, bbox in enumerate(merged_bboxes):
        if bbox.width > min_physical_width and bbox.height > min_physical_width:
            aspect_ratio = bbox.width / bbox.height

            if aspect_ratio < 25.0 and aspect_ratio > 0.05:
                is_invalid = False
                for t_bbox in table_bboxes:
                    if _box_of_figure(bbox, t_bbox, cur_page.tables):
                        continue
                    intersect = bbox & t_bbox
                    if intersect.is_valid and not intersect.is_empty:
                        intersect_area = intersect.width * intersect.height
                        bbox_area = bbox.width * bbox.height
                        t_bbox_area = t_bbox.width * t_bbox.height

                        if t_bbox_area > 0 and (intersect_area / t_bbox_area) > 0.50:
                            is_invalid = True
                            break
                        if bbox_area > 0 and (intersect_area / bbox_area) > 0.80:
                            is_invalid = True
                            break

                if is_invalid:
                    continue

                bbox = bbox.intersect(page.rect)
                if not bbox.is_valid or bbox.is_empty:
                    continue
                # a box of a flowchart taken for a table is a part of the figure, not a table of the thesis
                cur_page.tables = [table for table in cur_page.tables if not _box_of_figure(bbox, table.bbox, cur_page.tables)]
                cur_page.tables = [
                    table for table in cur_page.tables
                    if fitz.Rect(table.bbox) not in charts
                    or (bbox & fitz.Rect(table.bbox)).get_area() <= 0.5 * fitz.Rect(table.bbox).get_area()
                ]

                description, found_side = find_image_description(
                    (bbox.x0, bbox.y0, bbox.x1, bbox.y1),
                    cur_page.text_blocks,
                    priority_side,
                )

                if description and priority_side is None:
                    priority_side = found_side

                try:
                    pix = page.get_pixmap(clip=bbox, matrix=VECTOR_RENDER_ZOOM)
                    img_path = f"images/p{page_index}_vec_{i}.png"
                    pix.save(img_path)
                    logger.info(f"Successfully saved vector image: {img_path}")
                except Exception as e:
                    logger.error(f"Failed to save vector image for page {page_index}, rect {i}: {e}")
                    continue

                cur_page.images.append(
                    ImageInfo(
                        path=img_path,
                        bbox=(bbox.x0, bbox.y0, bbox.x1, bbox.y1),
                        width=pix.width,
                        height=pix.height,
                        image_type="vector",
                        description=description,
                    )
                )

    return priority_side


def extract_raster_images(
    blocks: list,
    drawings: list,
    page_width: float,
    page_height: float,
    page_index: int,
    cur_page: PageData,
    priority_side=None,
) -> str:
    """
    Extracts raster images from PDF blocks, filters them (removes backgrounds, small icons), and saves them to images.

    Args:
        blocks (list): A list of blocks extracted from page.get_text("dict")["blocks"].
        drawings (list): A list of vector drawings on the page, used for collision detection.
        page_width (float): The width of the page.
        page_height (float): The height of the page.
        page_index (int): The index of the current page, used for generating image filenames.
        cur_page (PageData): The data object for the current page where extracted image metadata is appended.
        priority_side (str, optional): The preferred side (above/below) to look for descriptions.

    Returns:
        str: The updated priority_side for images.
    """
    for block in blocks:
        if block["type"] == 1:
            x0, y0, x1, y1 = block["bbox"]
            phys_width = x1 - x0
            phys_height = y1 - y0
            img_rect = fitz.Rect(block["bbox"])

            min_physical_width = 20
            min_physical_width = 20

            if phys_width < min_physical_width or phys_height < min_physical_width:
                continue

            if phys_width < 40 and phys_height < 40:
                is_inline_with_text = False
                for t_block in cur_page.text_blocks:
                    t_rect = fitz.Rect(t_block.bbox) + (-2, -2, 2, 2)
                    if img_rect.intersects(t_rect):
                        is_inline_with_text = True
                        break

                is_in_drawing = False
                for d in drawings:
                    d_rect = fitz.Rect(d["rect"])
                    if (
                        d_rect.width < page_width * 0.9
                        and d_rect.height < page_height * 0.9
                    ):
                        if img_rect.intersects(d_rect):
                            is_in_drawing = True
                            break

                if is_inline_with_text and not is_in_drawing:
                    continue

                if not is_in_drawing and block["width"] < 150 and block["height"] < 150:
                    continue

            if phys_height > 0:
                aspect_ratio = phys_width / phys_height
                if aspect_ratio > 15.0 or aspect_ratio < 0.15:
                    continue

                if phys_height < 35 and aspect_ratio > 2.5:
                    continue

            try:
                pix = fitz.Pixmap(block["image"])
                if pix.is_unicolor:
                    continue
            except Exception as e:
                logger.warning(f"Failed to create Pixmap for block {block.get('number')} on page {page_index}: {e}")
                pass

            is_background = False
            if img_rect.height < 60:
                for t_block in cur_page.text_blocks:
                    for line in t_block.lines:
                        t_rect = fitz.Rect(line.bbox)
                        intersect = img_rect & t_rect
                        if intersect.is_valid and not intersect.is_empty:
                            overlap_area = intersect.width * intersect.height
                            img_area = img_rect.width * img_rect.height
                            if overlap_area / img_area > 0.6:
                                is_background = True
                                break
                    if is_background:
                        break

            if is_background:
                continue

            description, found_side = find_image_description(
                block["bbox"], cur_page.text_blocks, priority_side
            )
            if description and priority_side is None:
                priority_side = found_side

            ext = block.get("ext", "png")
            img_path = f"images/p{page_index}_b{block['number']}.{ext}"

            try:
                with open(img_path, "wb") as img_file:
                    img_file.write(block["image"])
                logger.info(f"Successfully saved raster image: {img_path}")
            except Exception as e:
                logger.error(f"Failed to save raster image {img_path}: {e}")
                continue

            cur_page.images.append(
                ImageInfo(
                    path=img_path,
                    bbox=block["bbox"],
                    width=block["width"],
                    height=block["height"],
                    image_type="raster",
                    description=description,
                )
            )

    return priority_side