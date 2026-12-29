# Annotations: user stories

What people write, what their run receives, and what they see. Written to settle the API before the schema and the UI.
Syntax marked `proposed` isn't built. What is built: `annotations.md`. The store: `docs/rfcs/input-facts.md`.

## The problem

Our teams mark interesting areas of images, then use them in training sets and test sets. Today those areas stay with the person or team who marked them.

We want to open one image and see every area that any team marked on it, with its label and who marked it. Then we want to reuse those areas without marking them again.

The five stories below follow one set of areas from marking to results. Names and numbers in them are examples. Each story says what people write, what their code receives, and what they see.

## Story 1: Dana marks an area

**Problem.** Dana's denoising team needs flat, dark areas to measure noise. On a raw image, a crop has to start on a green pixel and have an even width and height, or the color pattern shifts.

**What she does.** She opens the image on the Inputs page and draws a box. She labels it `flat-dark` and saves it in the set `noise/flat-areas`, shared with her project.

**What she sees.** The box slides to the nearest position that fits her rule. She picks the rule once, and other people can have their own:

```yaml
# proposed: not built yet
align to green:
  x: odd          # where green is on this sensor's first row
  y: even
  width: multiple of 2
  height: multiple of 2
```

The saved area is in the image's own pixels, so other teams can use it without knowing the rule. This is a small addition that can come on its own.

## Story 2: another team reuses it

**Problem.** Yoav, on the demosaic team, works on the same image in another project. He doesn't know that Dana already marked its flat areas.

**What he does.** He opens the image in his own project. There is nothing to configure.

**What he sees.** All the annotations shared on this image, grouped by team and set, each with its label and author. He can hide the sets he doesn't need. He can use Dana's areas but not change them, and he adds his own in his team's set.

**What this needs.** Today a project sees its own shared sets and its parent projects' sets. Two teams in separate projects don't see each other's. Sharing between teams needs one more choice when saving a set: only me, my project, or everyone who can open the image.

## Story 3: the areas become a test set

**Problem.** Dana changed the denoiser. She wants to know if noise got better in the flat, dark areas, not on the whole image.

**What she writes.** Her batch picks areas by set and label:

```yaml
# proposed: not built yet
noise-check:
  inputs: [night/*.raw]
  annotations:
    sets: [noise/*]
    only: {label: flat-dark}
    per: input.annotation   # one run per area; by default, one run per image
```

**What her run receives.** The image and the area:

```python
# proposed: context.annotation is not built yet
def run(context):
    area = context.annotation.region   # {type: 'bbox', x, y, w, h}
    image = load(context.input_path)
    crop = image[area['y']:area['y'] + area['h'], area['x']:area['x'] + area['w']]
    return {'noise': measure_noise(denoise(crop))}
```

**What she sees.** One result per area, named after its label and compared with the same area on the reference branch. If someone moved the box since, QA-Board says so instead of comparing two different areas.

**What works today.** She ticks boxes in the viewer and saves them as a collection of crops. A batch on that collection runs once per crop, and the run receives `context.input_region`. The run records which annotation it came from, with its labels, set and version when the collection was saved. It's compared with the same annotation on the reference, and QA-Board says when the box was redrawn since.

## Story 4: the areas become a training set

**Problem.** Yoav wants to train on every `flat-dark` and `texture` area, from his team and Dana's. He has to be able to train again later on exactly the same areas.

**What he writes.**

```python
# proposed: qaboard.annotations is not built yet
import qaboard

areas = qaboard.annotations.list(sets=['noise/*', 'demosaic/*'], labels=['flat-dark', 'texture'])
for area in areas:
    crop = load_crop(area.input.absolute_path, area.region)
    train_on(crop, label=area.label)
```

**What he sees.** His training run lists the annotations it used and their versions. If Dana moves a box next week, his earlier result still says what it was trained on.

**What works today.** He can save areas as a versioned collection and read it with `qaboard.collections.get()`. Each item has its region, but not its label.

## Story 5: a part of a sound recording

**Problem.** An audio team wants to measure speech quality only where there is wind noise.

**What changes.** Only the region: a time range instead of a box. Sets, labels, sharing, the batch file and `context.annotation` stay the same.

```python
# proposed: only 'bbox' is accepted today
{'type': 'bbox', 'x': 120, 'y': 64, 'w': 256, 'h': 256}   # an area of an image
{'type': 'interval', 'start': 12.4, 'end': 15.0}          # seconds of a recording
```

**What they see.** The range is highlighted in the audio player, with one result per range. Every region already has a `type`, so adding this one needs no database change.

## What exists and what is missing

**Built, on this branch:**

- Draw boxes with labels and a note, in personal sets or sets shared with the project
- See them on the input and on its runs' images, and find inputs by label
- Save boxes as a collection of crops, and run a batch on it

**Missing, in the order we need them:**

1. Share sets between teams in separate projects (story 2)
2. Pick annotations in a batch (story 3)
3. Read annotations from Python, with their labels (story 4)
4. Snap boxes to a rule, like aligning to green (story 1)
5. Regions other than boxes (story 5)

## Questions to settle

**To check with our teams**

- How do they mark areas today, and in which tool or format?
- Do they need anything other than boxes, such as polygons or masks?
- Do two teams open the same file, or does each have its own copy? Seeing everyone's annotations on one image depends on it.

**For the maintainer**

- Can a set be shared with everyone who can open the image, or should teams share through a parent project?
- If a batch can pick annotations, do collections still need crops?
- Which of the missing parts must be in the first version?
