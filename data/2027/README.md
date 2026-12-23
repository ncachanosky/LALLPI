# LALLPI v2 (2027) data: in development

**Not released. Work in progress, subject to major revision. Do not cite or use it.**

- `source_inventory.csv`: where to find each missing annual address in the five pilot countries (Argentina, Bolivia, Ecuador, El Salvador, Mexico).
- `raw/`: speech texts. Not tracked in git until redistribution rights are confirmed.

`STATUS` in the inventory:

| Value | Meaning |
|---|---|
| `official_text` | Text or download page on a government, legislature or embassy site |
| `secondary_text` | Full text on a news or other site |
| `address_known_no_text` | The address is reported or cited, but no full text found |
| `not_found` | Nothing located yet |
| `excluded` | A text exists but does not meet the rules below |

## Which speech counts

- The yearly report or message to the legislature, whatever its date. In a president's first year, the inaugural address if there was no yearly report.
- Bolivia: the yearly report to the legislature.
- Mexico: the September message on the government report. 2016 is treated as missing because only a short recorded message exists.

`TEXT_VERIFIED` stays `no` until someone has opened the full text and checked the speaker, date and completeness. `partial` means a text is in hand but part of the address is, or may be, missing.
