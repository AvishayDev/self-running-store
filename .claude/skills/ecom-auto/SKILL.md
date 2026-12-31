---
name: ecom-auto
description: Runs the whole ecom pipeline end to end for an Israeli, Hebrew store without stopping for questions - scout, spy, source, price, brand, illustrated RTL store, legal pages, ads - leaving only what the owner must do. Use when the user says "תבנה לי חנות", "חנות חדשה בתחום X", "תעשה הכול אוטומטית", "build me a store automatically", or pastes payment links to connect.
argument-hint: "[niche, or payment links]"
---

# ecom-auto

This builds one static store by hand. To set up the self-running system, use `/setup-ecom` instead.

Do the whole pipeline in one go. Make each choice yourself, say why in one line, and carry on. Speak Hebrew.
If the user pasted payment links or business details, just run `connect` or `business` and report what is left.

For a new store, move an existing `store/` to `stores/<name>/` first. Never overwrite it.

1. **Scout.** Find 5 growing stores with web search, then `ecom-scout inspect` each. Record ads and traffic with their source in `store/viral.json`. Unknown views stay null.
2. **Filter for Israel.** Prefer light, non-electric, no medical claims, no brands, customer price under $75 (VAT-free personal import; check the current threshold), landed cost under 40% of price. Check Israeli sellers' prices.
3. **Spy.** `ecom-spy fetch` the winner, so the sweep can compare.
4. **Source.** `ecom-source add-quote`, `compare`, `check`. Read list prices with the region set to Israel. Stop at a CAPTCHA. Anything not read is an estimate: label it.
5. **Brand.** A short Hebrew name; check that the domain is free (RDAP).
6. **Write** `store/config.json` (exchange rate from the Bank of Israel) and `store/product.json`, in the shape of `engine/config.json` and `engine/demo/mat.json`: three `options`, `facts_verified: false`, Hebrew `copy`. State only what a supplier listing supports.
7. **Design.** Pick `theme` in `store/config.json`: `{"look": "emerald|midnight|ember|plum|graphite|olive|ocean|rose"}`, or your own `{"deep","paper","accent","font"}` (fonts: serif, thin, round, poster). Read `${CLAUDE_SKILL_DIR}/model-guide.md` and write the product as `model` in `store/product.json`. This is what makes the store: study the supplier's photos and build the real parts, 12 to 40 of them, in 3 to 6 named layers. A real 3D file goes in `store/art/model.glb` instead. Headline: 2 to 4 words. No AI "photos" of a product nobody has held.
8. **Launch.** `python3 ${CLAUDE_SKILL_DIR}/launch.py all`, then `ecom-build/build.py sweep`. Then look at it: see "The bar" below.
9. **Ads.** Three 9:16 scripts in `store/ads/scripts.md`.
10. **Report** the profit per option, what is estimated, and the blockers `launch.py check` lists.

## The bar

Every store must have all twelve. The page builds them by itself; your part is the palette, the short headline and a good model.

| | What it means here |
|---|---|
| Color palette | three colours, corrected in code until they are readable |
| Display font | one huge headline that works as a sign |
| Full bleed | the opening fills the screen and the product runs off its edge |
| 3D model | the product is built from parts, not drawn |
| Studio lighting | softboxes reflect in the materials and move with the scroll |
| Smooth scroll | the page glides |
| Sticky section | the product stays, only the text moves |
| Exploded view | scrolling takes it apart, with a name on every layer |
| Parallax | the camera goes in between the layers |
| Glassmorphism | cards of blurred glass over the product |
| Bento grid | the facts in one glance: cancellation, delivery, uses |
| Magnetic button | the buy button leans toward the mouse |

Open the page in a browser at 1440 and at 390 wide and take a screenshot at the top, in the steps, in the exploded view, inside, at the cards and at the order form. Set `lenis.scrollTo(y,{immediate:true})` and wait two seconds before each one. Fix the model and look again until: it is recognisably this product, no part floats or flickers, the layers are clearly separate, no label covers the product, and all text is easy to read. `launch.py check` prints what else is missing under "עיצוב".

Without WebGL the page is flat: `store/art/hero.svg`, `layers.svg` and `cat.svg`, each with a Hebrew aria-label, are optional pictures for that case.

Never set `facts_verified` or `sample_received` without the owner saying so. Never order, pay, publish or open accounts.
