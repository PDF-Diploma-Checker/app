"""What an analysis found, in the form the reader, the exports and the terminal version use."""

from common.findings import finding_kind


def report_findings(final_report):
    """The findings of `final_report` (FinalReport of the pipeline) as dicts: page (from 0), category, scope,
    found_text, comment, coords {x, y, w, h} and extra_rects (further lines of the same finding)."""
    report_objects = getattr(final_report, "linguistics_errors", [])
    ui_report = []
    for error in report_objects:
        if isinstance(error, dict):
            page_nr = error.get("page", error.get("page_number", error.get("page_start", 1)))
            bbox = error.get("bbox", error.get("bounding_box", None))
            single_x = error.get("x", None)
            single_y = error.get("y", None)
            err_coord = error.get("error_coordinate", None)
            category = error.get("category", error.get("ruleId", "Błąd językowy"))
            text = error.get("content", error.get("text", error.get("matched_text", "[Brak tekstu]")))
            comment = error.get("message", error.get("msg", error.get("comments", "Znaleziono błąd.")))
        else:
            page_nr = getattr(error, "page", getattr(error, "page_number", getattr(error, "page_start", 1)))
            bbox = getattr(error, "bbox", getattr(error, "bounding_box", None))
            single_x = getattr(error, "x", None)
            single_y = getattr(error, "y", None)
            err_coord = getattr(error, "error_coordinate", None)
            category = getattr(error, "category", getattr(error, "ruleId", "Błąd językowy"))
            text = getattr(error, "content", getattr(error, "text", getattr(error, "matched_text", "[Brak tekstu]")))
            comment = getattr(error, "message", getattr(error, "msg", getattr(error, "comments", "Znaleziono błąd.")))

        if not isinstance(page_nr, int) or page_nr <= 0:
            page_nr = 1

        x, y, w, h = 50.0, 50.0, 20.0, 20.0
        if err_coord and isinstance(err_coord, list) and len(err_coord) > 0:
            first_coord = err_coord[0]
            if isinstance(first_coord, dict) and "coordinates" in first_coord:
                bbox_list = first_coord["coordinates"]
                if len(bbox_list) >= 4:
                    x1, y1, x2, y2 = bbox_list[:4]
                    x, y = float(x1), float(y1)
                    w, h = float(x2 - x1), float(y2 - y1)
                if first_coord.get("page", -1) != -1:
                    page_nr = first_coord["page"]
        elif isinstance(bbox, (list, tuple)):
            if len(bbox) == 4:
                x1, y1, x2, y2 = bbox
                x, y = float(x1), float(y1)
                w, h = float(x2 - x1), float(y2 - y1)
            elif len(bbox) == 2:
                x, y = float(bbox[0]), float(bbox[1])
        elif single_x is not None and single_y is not None:
            x, y = float(single_x), float(single_y)

        if w <= 0:
            w = 20.0
        if h <= 0:
            h = 20.0

        extra_rects = []
        if isinstance(err_coord, list):
            for c in err_coord[1:]:
                bl = c.get("coordinates") if isinstance(c, dict) else None
                if bl and len(bl) >= 4 and c.get("page", -1) != -1:
                    x1, y1, x2, y2 = (float(v) for v in bl[:4])
                    extra_rects.append({
                        "page": c["page"],
                        "coords": {"x": x1, "y": y1, "w": max(x2 - x1, 1.0), "h": max(y2 - y1, 1.0)},
                    })

        scope = finding_kind({"category": str(category), "comment": str(comment)})
        ui_report.append({
            "page": page_nr,
            "category": str(category),
            "scope": scope,
            "found_text": str(text),
            "comment": str(comment),
            "coords": {"x": x, "y": y, "w": w, "h": h},
            "extra_rects": extra_rects,
        })


    return ui_report
