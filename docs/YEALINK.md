# PhotonVox and Yealink phones

Written 2026-12-23. **Built on branch `feature/yealink`, behind a setting that is off (`YEALINK_PHONES`). No real phone and no Yealink account has been used
yet**: section 9 is the list for the bench.

(The other sections are being written on this branch. Section 5 comes first because the button page, feature/phone-buttons, needs it.)

## 5. Buttons and key modules, as Yealink writes them

*The layout itself (which buttons a phone has, who changes them, the page) is the brand-neutral one of feature/phone-buttons. This is only what a Yealink phone can
hold and how it's written.* The writer is one function: `app/yealink/buttons.py`, `lines(model, buttons)`: a list of buttons in, the settings out, in order. Its `Button`
is a small provisional type until that model exists.

### What each model has

A model's own line is always on key 1, so one fewer than the keys below is free. Pages: a phone shows some of its keys at a time and has a key to turn the page.

| Model | Its keys | As pages | Key module | Modules | Keys on a module |
|---|---|---|---|---|---|
| **T42S**, T41S, T42U, T42G | 15 | 3 of 5 | none fits | | |
| **T46S**, T46G | 27 | 3 of 9 | EXP40 | up to 6 | 40 (2 pages of 20) |
| **T48S**, T48G | 29 | one touch screen | EXP40 | up to 6 | 40 (2 pages of 20) |
| T43U, T44U, T44W | 21 | 3 of 7 | EXP43 | up to 3 | 60 (3 pages of 20) |
| T46U | 27 | 3 of 9 | EXP43 | up to 3 | 60 (3 pages of 20) |
| T48U | 29 | one touch screen | EXP43 | up to 3 | 60 (3 pages of 20) |
| T53, T53W | 21 | 3 of 7 | EXP50 | up to 3 | 60 (3 pages of 20) |
| T54W | 27 | 3 of 9 | EXP50 | up to 3 | 60 (3 pages of 20) |
| T57W | 29 | one touch screen | EXP50 | up to 3 | 60 (3 pages of 20) |
| T33G, T33P, T34W | 12 | 3 of 4 | none | | |
| T40G | 3 | one | none | | |
| T31, T31G, T31P, T31W | 2 | one | none | | |
| T30, T30P | 0 | | none | | |
| CP920, CP925, CP960, CP965 | 0 | | none | | |

In code: `app/yealink/catalog.py` (`Model.keys`, `.page`, `.module`, `.modules`; `MODULE_KEYS`), `buttons.places(model, module)` for the key numbers and
`buttons.capacity(model)` for how many buttons fit. An EXP40 doesn't fit a T4 U phone, nor an EXP43 a T4 S one. From the third EXP40 on, the modules need a power
supply of their own.

### How a button is written

One key is five settings. On the phone: `linekey.<key>.…`. On a key module: `expansion_module.<module>.key.<key>.…`, the modules counted from 1 beginning at the phone,
the keys from 1 through all of a module's pages (key 21 of an EXP40 is the first on its second page).

```
linekey.2.type = 16
linekey.2.line = 1
linekey.2.value = 101
linekey.2.label = Ada Front
linekey.2.extension =
expansion_module.1.key.21.type = 13
expansion_module.1.key.21.line = 1
expansion_module.1.key.21.value = 7245550100
expansion_module.1.key.21.label = Main supplier
expansion_module.1.key.21.extension =
```

| Button (`Button.kind`) | `type` | `value` | On our phone systems |
|---|---|---|---|
| `line` (the phone's own) | 15 | | always key 1 |
| `watch` (a colleague's lamp; press to call) | 16 | the extension | works: the engine says who is on a call. **No pickup code**: PhotonVox leaves out FusionPBX's `**` and `*8` pickup on purpose (nobody takes another's call, `app/engine/defaults.py` EXCLUDED), so `.extension` stays empty |
| `dial` (speed dial) | 13 | the number, or a star code | 911, 933, 988 and 112 are refused: a button is pressed by mistake |
| `intercom` (speak on a colleague's speaker) | 13 | `*8<extension>` | the engine's own page to one extension |
| paging group | 13 | the group's extension | a `dial` button |
| `park` (a parking place) | 16 | `park+*5901` … `park+*5999` | the lamp shows a parked call; a press parks or takes it back. To be proven on the bench |
| `voicemail` | 12 | `*97` | the person's own box |
| `transfer`, `hold`, `conference`, `directory` | 3, 4, 1, 61 | | on the phone alone |
| `dnd`, `forward` | 5, 2 | | on the phone alone: PhotonVox doesn't know of it, so callers are treated as if the phone refused. Better not offered |
| `none` | 0 | | every key left over is written so, because a phone taken over still has the old provider's buttons |

- A label is up to 99 characters, a value up to 99. A blank label shows the value (on key 1, the phone's own label).
- **The phone keeps what a person changes on it.** Our files are fetched in "overwrite" mode (section 4.2), and then a key a person set on the phone itself wins over
  ours, until it is cleared there. The button page should say so.
- Up to firmware V84 the pickup code was called `linekey.X.pickup_value`; from V85 on it's `linekey.X.extension`. We need neither.

Sources: Yealink's administrator guide V85.1, "Line Key Configuration", "Ext Keys Configuration" (key numbers, types, lengths; the module tables) and "Page Tips"
([copy hosted by Vonage](https://assets.vonage.com/sfdc/vbs/CertifiedPhonesUG/Yealink+SIP-T2+Series+T4+Series+T5+Series+CP920+IP+Phones+Administrator+Guide+V85.1.pdf));
[Yealink's table of which module fits which phone](https://support.yealink.com/docs/exp55/expansion-module/3c415eefdff144d194dced4d5137d2ea). T44U, T44W, T31W, T33P and T34W
came after that guide: their numbers are from product pages.
