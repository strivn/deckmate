# <Name>

<One paragraph: who the character is, what it looks like, and what it is doing while it works.>

## Consistency rules

Every master must keep these. Check each one at full size before accepting an image.

1. <Body shape and proportions, e.g. "round body, head as wide as the body, no neck">
2. <Face: eyes, mouth, what they look like at rest>
3. <Clothing or markings that never change>
4. <Prop, if any, and which hand or side holds it>
5. Facing: <left, right or front>; exactly <n> visible arms or paws.
6. Pixel art with a dark one-pixel outline, flat shading, transparent background.

## Palette

| Part | Colour |
| --- | --- |
| <body> | #RRGGBB |
| <accent> | #RRGGBB |
| outline | #0A0403 |

## References

Files in this character's `refs/` folder, in the order they are passed with `--ref`:

1. `refs/<file>.png`: <what it shows and what to take from it>

## Prompt block

> <Name>, <one sentence that fixes the look: body, colours, outline, style>. Pixel art, dark one-pixel outline, flat shading, transparent background, the whole figure in frame.

## Poses

One master per pose. Motion (bob, blink, symbols) is drawn in code, so a pose is a still.

| Pose | deckmate statuses | What the character does |
| --- | --- | --- |
| working | working, planning | <busy at its task> |
| idle | idle, done, error | <resting or asleep> |
| question | question, plan-question | <the working master; a "?" bubble pops up in code> |
| permission | permission, plan-permission | <the working master; a "!" bubble pops up in code> |
