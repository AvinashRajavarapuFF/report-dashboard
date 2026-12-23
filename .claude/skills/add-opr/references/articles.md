# Writing an issue's articles (text_<date>.json and curtext_<date>.json)

The dashboard shows these files as they are, so they must be right. Readers are oil traders: they want what happened,
the exact numbers, who said what, and what to watch. Everything comes from this issue's PDF.

## How to work

1. Run `py opr/pdf_text.py <date>`. It prints the page-text file (`=====PAGE n=====` before each page), the section
   map, and the last page to read (the Subscriber Notes page).
2. Read page 1 (front page: the issue line and the lead stories) and page 2 (the contents list), then every page up
   to the Subscriber Notes heading. International Crude starts right after the front page.
3. Front-page stories end with "(continued on page N)"; the rest is on page N after "...from page 1". Read both parts
   and write one article.
4. Write the files with a short Python script (`json.dump(obj, f, ensure_ascii=False, indent=1)`, UTF-8 without BOM).
   That avoids escaping mistakes.
5. Run `py opr/check.py <date>` until it prints OK.

## What to include

- Every news and market-analysis article from page 1 up to (not including) **Subscriber Notes**, in the order printed:
  front-page stories first (each with its own section label), then the sections in page order (International Crude,
  Americas Crude, Gasoline, Jet, Diesel, Tankers, News, Refinery updates). The daily "Platts ... Market Analysis /
  Commentary" pieces count as articles.
- **Leave out** the Gas Liquids, Marine Fuel, Resid and Feedstocks sections (naphtha, VGO and other feedstock
  articles), and their charts. A crude or products article that only mentions naphtha or fuel oil stays.
- No price tables. Prices are read separately by `opr/prices.py`.

## text_<date>.json

```json
{
  "issue": {"date": "2026-12-22", "volume": 104, "issue": 244},
  "articles": [ ... ],
  "charts": [ ... ],
  "glossary_terms": [ ... ]
}
```

`issue` is the page-1 line ("Volume 104 / Issue 244 / December 22, 2026").

### Each article (all 11 fields, in this order)

| Field | What to write |
|---|---|
| `section` | The section it is printed in: `News`, `International Crude`, `Americas Crude`, `Gasoline`, `Jet`, `Diesel`, `Tankers` or `Refinery updates`. Front-page stories use the label printed above them. |
| `title` | The headline exactly as printed, including a prefix such as `OIL FUTURES:` or `REFINERY NEWS:`. |
| `pages` | Every page the article is on, in reading order, e.g. `[1, 16, 17]`. Numbers, not text. |
| `region` | One of: Global, US, Americas, Canada, Latin America, Brazil, Europe, North Sea, Mediterranean, Russia, Caspian, Central Asia, Middle East, Africa, West Africa, Asia, China, India, Australia, Atlantic Basin. |
| `impact` | `high`, `medium` or `low`, for a crude and products trader today (see below). |
| `impact_reason` | One sentence: why that impact, with the key printed numbers. |
| `opr_bullets` | The bullet lines printed under the headline, as printed. `[]` if there are none. |
| `key_points` | 3 to 10 sentences with the facts: what, how much, when, who, source. Keep the printed numbers, units and dates exactly. Close to the article's own words; no opinion that is not in the article. |
| `prices` | Every number a trader would note from the article: `{"label", "value", "unit", "change", "note"}`, all text. `value` as printed (`"84.34"`); `change` with its sign as printed (`"+$2.67/b"`) or `null`; `note` for the date, basis or period, or `null`. `[]` if none. |
| `quotes` | Every direct quote (text inside quote marks): `{"text", "speaker"}`. `text` word for word, without the quote marks; use `...` only where you skip words. `speaker`: name, role and organisation as printed, plus when or where if given. `[]` if none. |
| `trader_watch` | 1 to 3 things to watch next, taken from the article: dates, levels, decisions, risks it names. No guesses beyond the text. |

**Impact.** `high`: moves benchmarks or flows now (benchmark settlements and big moves, supply disruptions or attacks,
OPEC+ decisions, major outages, sanctions that change flows). `medium`: regional prices, spreads or flows, notable
refinery events, official data releases, daily market analysis with clear moves. `low`: long-term plans, company and
policy news, small items. Usually about one in ten articles is high.

Example article (made up, to show the shape only):

```json
{
  "section": "Americas Crude",
  "title": "Example pipeline sets March allocation at 20% for heavy barrels",
  "pages": [5, 6],
  "region": "Canada",
  "impact": "medium",
  "impact_reason": "20% heavy allocation keeps export capacity tight; Example Heavy at -$20.10/b.",
  "opr_bullets": ["Light crude allocation at 15%"],
  "key_points": [
    "Example Pipeline Co. set March allocation on its 1 million b/d line at 20% for heavy and 15% for light barrels (Feb. 20).",
    "The company said demand for its capacity stayed strong."
  ],
  "prices": [
    {"label": "Heavy allocation", "value": "20", "unit": "%", "change": null, "note": "March"},
    {"label": "Example Heavy", "value": "-20.10", "unit": "$/b", "change": "-0.35", "note": "vs WTI CMA"}
  ],
  "quotes": [{"text": "Demand for our capacity remains strong", "speaker": "Jane Doe, spokesperson, Example Pipeline Co. (Feb. 20)"}],
  "trader_watch": ["April allocation notice due in late March."]
}
```

### charts

Every chart or graphic on the pages you used (not those of left-out sections):
`{"title": "<as printed>", "page": 7, "message": "<what it shows, one or two sentences from its labels>",
"latest_values": "<readings printed on it, as text>" or null}`.

### glossary_terms

40 to 100 terms used in this issue's articles (benchmarks, grades, exchanges, abbreviations, market terms):
`{"term": "EFS", "full_form": "Exchange of Futures for Swaps", "definition": "<one plain sentence>"}`. General
definitions only, no numbers from the issue.

## curtext_<date>.json

```json
{
  "indexLead": ["<line>", "<line>", "<line>", "<line>"],
  "lead": ["<b>Headline sentence.</b> Detail with <b>key numbers</b>.", "...", "...", "..."],
  "watch": [{"text": "<b>Topic:</b> what to watch, with numbers.", "src": "p.3"}, "... 8 or 9 items"]
}
```

- `indexLead`: 4 one-line headlines (at most about 120 characters) for the issue's card on the home page: the most
  important stories with their key numbers. Plain text, no tags.
- `lead`: 4 short paragraphs for the top of the Snapshot. Start each with a bold summary sentence; put key numbers in
  `<b>`. Only `<b>` and `</b>` tags.
- `watch`: 8 or 9 items for the trader watch-list, most important first. `text` starts with a bold topic; `src` gives
  the pages, `"p.3"` or `"p.1, 17"`.
- Every number must be printed in the issue. Name a futures contract month only if the issue prints it and it is
  still trading on that date (after an expiry, "front month" is safer than an old month name).

## Quality checks before you finish

- Each quote is copied from the page text, not retyped. `check.py` rejects quotes that are not word for word (it
  allows page breaks and "continued on page" jumps inside a quote).
- Each number is as printed. When the PDF contradicts itself (two different numbers for the same thing), keep what
  each article prints and tell the user.
- No article from a left-out section; no article from Subscriber Notes or the price pages.
- All sections in printed order; nothing skipped between page 1 and Subscriber Notes.
