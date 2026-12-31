"""
The K3 detector on a photo, or on a region of it (a crop of a collection): it saves the photo, and logs its boxes in
media.jsonl, like website/docs/user-guide/annotations.mdx tells projects that use `qa run` to do.
"""
import json
import os
import sys
from pathlib import Path

from PIL import Image

EXAMPLE = Path(os.environ['DETECTOR_EXAMPLE'])   # examples/detection-eval, or a copy
sys.path.insert(0, str(EXAMPLE / 'qa'))
import models  # noqa: E402
from detector import CLASSES, Detector  # noqa: E402
from evaluate import missed_labels  # noqa: E402

BUILD = Path(__file__).resolve().parent.parent / 'build'   # flags.json: what the commit changed, labels.json: by photo
FLAGS = {'quant_calibration': 'percentile', 'quant_percentile': 99.999, 'quant_per_channel': True, 'quant_keep_fp32': 'first-conv'}


def labels_in(photo, region):
    """The labels of the photo, or those whose center is in the region, in its pixels"""
    ids = {name: class_id for class_id, name in CLASSES.items()}
    x0, y0, w0, h0 = (region['x'], region['y'], region['w'], region['h']) if region else (0, 0, 1e9, 1e9)
    boxes = []
    for label in json.loads((BUILD / 'labels.json').read_text())[photo]:
        x, y, w, h = (label['region'][k] for k in 'xywh')
        if x0 <= x + w / 2 < x0 + w0 and y0 <= y + h / 2 < y0 + h0:
            box = [max(x - x0, 0), max(y - y0, 0), min(x + w - x0, w0), min(y + h - y0, h0)]
            boxes.append({'category_id': ids[label['key']], 'box': box, 'iscrowd': 0})
    return boxes


def run(context):
    # what the commit changed, like in the example: here, also the model it ships
    flags = {**FLAGS, 'model': 'fp32', 'score_threshold': 0.25, 'nms_iou': 0.5,
             **json.loads((BUILD / 'flags.json').read_text())}
    photo = Image.open(context.input_path).convert('RGB')
    region = context.annotation['region'] if context.annotation else None
    if region:
        photo = photo.crop((region['x'], region['y'], region['x'] + region['w'], region['y'] + region['h']))
    if flags['model'] == 'int8':
        calibration = sorted((EXAMPLE / 'inputs' / 'slices' / 'calib').glob('*.jpg'))
        model, anchors = models.int8(320, flags, calibration)
    else:
        model, anchors = models.fp32(320)
    detector = Detector(model, anchors, 320, threads=4, quantized=flags['model'] == 'int8')
    found = detector.detect(photo, flags['score_threshold'], flags['nms_iou'])

    photo.save(context.output_dir / 'photo.jpg', quality=92)
    line = {
        '_step': 0, 'key': 'detections', 'kind': 'image', 'index': 0, 'path': 'photo.jpg',
        'width': photo.width, 'height': photo.height,
        'boxes': [
            {'x': round(x1, 1), 'y': round(y1, 1), 'w': round(x2 - x1, 1), 'h': round(y2 - y1, 1), 'label': CLASSES[c], 'score': round(score, 2)}
            for c, score, (x1, y1, x2, y2) in found
        ],
    }
    (context.output_dir / 'media.jsonl').write_text(json.dumps(line) + '\n')

    labels = labels_in(context.input_path.name, region)
    missed = missed_labels(labels, [{'category_id': c, 'score': score, 'box': box} for c, score, box in found])
    return {'recall': round(1 - len(missed) / len(labels), 3) if labels else None, 'detections': len(found)}
