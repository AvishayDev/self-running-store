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
7. **Draw** `store/art/hero.svg`, `layers.svg`, `cat.svg` (the third is the "uses" picture), each with a Hebrew aria-label. No AI "photos" of a product nobody has held. Change the colours at the top of `style.css` to suit the brand.
8. **Launch.** `python3 ${CLAUDE_SKILL_DIR}/launch.py all`, then `ecom-build/build.py sweep`. Screenshot desktop and 390px, look, and fix.
9. **Ads.** Three 9:16 scripts in `store/ads/scripts.md`.
10. **Report** the profit per option, what is estimated, and the blockers `launch.py check` lists.

Never set `facts_verified` or `sample_received` without the owner saying so. Never order, pay, publish or open accounts.
