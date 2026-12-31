# The 3D product (`model`)

One JSON object describes the product as real parts. The page builds it in the browser, lights it, and uses the same object for the opening screen, the turntable, the exploded view, the dive inside and the order form. `watch.model.json` is a full example.

```
{"pose":"lie|stand|face","zoom":1,
 "materials":{"body":{"kind":"plastic","color":"#rrggbb"}},
 "layers":[{"label":"שם קצר בעברית","parts":[{"shape":"box","size":[10,2,6],"mat":"body","at":[0,1,0]}]}]}
```

**Space.** Any unit, real proportions. Y is up, X is the width, Z points to the viewer, the product is centred on X and Z. Model it assembled: parts of neighbouring layers touch, and never share exactly the same surface.
**pose.** `lie`: flat things seen from above (mat, tray). `stand`: things that stand (bottle, lamp, box). `face`: things you look at from the front (watch, clock, mirror); build them lying on their back, face up to +Y, with their top toward -Z.
**zoom.** 1 is the whole product in view. Up to 1.7 when long thin ends (straps, cables) may leave the screen.
**layers.** 3 to 6, from the top of Y to the bottom. Scrolling pulls them apart along Y, so split the product where it really comes apart. Labels: up to 18 characters, only parts the supplier page supports.

| shape | fields | for |
|---|---|---|
| `box` | `size:[x,y,z]`, `bevel` | cases, buttons |
| `cylinder` | `r`, `h`, `r2` (top radius), `bevel`, `flutes` | cups, caps, feet |
| `ring` | `r` (outer), `t` (band), `h`, `square`, `flutes` | rims, gaskets |
| `sphere` | `r`, `squash` | knobs, drops |
| `cushion` | `size:[x,y,z]`, `corner` 0.2 square to 1 round, `puff` 0.2 flat to 1 pillow | textiles, mats, soap, soft or moulded shells |
| `lathe` | `points:[[radius,y],...]` from bottom to top along the outside, `smooth`, `flutes` | bottles, vases, lamps, any turned shape |
| `tube` | `path:[[x,y,z],...]`, `r`, `closed` | cables, handles, wire, stitching |
| `strap` | `path:[[y,z],...]`, `w` (along X), `w2`, `t` | belts, bands, bag handles |
| `outline` | `outline:[[x,z],...]`, `h`, `smooth`, `bevel`, `holes:[[x,z,r]]` | any flat silhouette (its second axis points to -Z) |
| `gear` | `r`, `n` teeth, `h`, `spokes` | mechanisms |
| `text` | `text`, `size` | a short printed word, lying on a surface; put it slightly above |

Every part also takes `mat`, `at:[x,y,z]` (its centre), `rot:[x,y,z]` in degrees, `scale`, `spin` (degrees a second, only for what really turns) and `repeat:{"n":12,"r":8}` (copies in a circle around Y, with `from` and `arc` in degrees). `flutes:{"n":80,"depth":0.4}` cuts a coin edge or a grip.

**Material kinds:** gold brass steel copper blackmetal paintedmetal brushed sunburst foil leather fabric fur plastic gloss matte silicone rubber ceramic wood paper glass liquid gem glow. Optional: `color`, `rough` 0.05 to 1, `tile` (finer texture above 1), and for fur `length` (0.03 to 0.12 of the product) and `density`.

**What makes it look real**
- 12 to 40 parts. The small ones sell it: seams, screws, feet, a rim, a second material where two parts meet.
- Rounded edges everywhere. Nothing real has a perfectly sharp corner.
- Two or three materials that contrast: soft with hard, matte with shiny. One accent colour.
- Colours of the real product. Never pure black or pure white.
- No brand names, logos, certification marks, or parts the product does not have.

Limits: 12 layers, 90 parts, 80 points in a path.
