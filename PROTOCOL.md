# How it works

Found and tested on three spliced Govee H70B6 (90 × 32 LEDs) in December 2026. Unofficial.

## 1. The way of a picture

1. A small web server in the home network offers one file.
2. The command `ptUrl` with the address of that file goes to the curtain through Govee's message broker (AWS IoT, MQTT
   over TLS, port 8883, with the certificate of your own account).
3. The curtain downloads the file itself. Plain `http` inside the home network is fine.
4. The curtain answers on the account topic.

The LAN API (UDP 4001–4003) ignored `ptUrl` in all tests. It still works for power, brightness and colour.

## 2. The command

```json
{"msg": {"cmd": "ptUrl", "cmdVersion": 0, "type": 1, "transaction": "u_1797…", "accountTopic": "…", "origin": 32,
         "data": {"value": ["<head>", "<address>", "<show>"], "write": true}}}
```

All three values are base64.

| Value | Bytes |
|---|---|
| head | `FC 01 05` · `3C 00` = 60 s for the download · `01` need cache · `01` length · `58` picture or GIF |
| address | the URL as text |
| show | `33 05 0A FE 00`, zeros up to 19 bytes, XOR of all bytes |

The address I use ends with `?id=1&type=3&md5=<md5 of the file>`, like Govee's own. The response carries
`ETag: "<md5 of the file>"`; according to ha-govee-pixel-light the pixel light refuses files without it.

## 3. The file

It is the raw effect, without packets:

- **Still picture:** `50 5E` · background `r g b` · `64 00 00` · number of layers · per layer: length (u16 LE) · `00` · PNG length (u16 LE) ·
  PNG · 8 bytes `00 00 64 01 64 00 00 00` · final `00`
- **Film:** `50 5D` followed by a normal GIF89a (one global palette, endless loop, delays as usual)

The first length counts the `00`, the PNG length field, the PNG and the 8 bytes. The PNGs here use a 4 KB zlib window like Govee's own; whether
other windows work was not tested on this path.

Each curtain shows its 30 columns mirrored, so every block of 30 columns is flipped before encoding. One picture
covers all spliced curtains; the command goes to the main curtain.

Largest film tested: 100 pictures, 103 KB. A 208 KB film uploaded with the Govee app also plays.

## 4. The answer

A message with `cmd: "ptUrl"`, the same `transaction` and `op.command[0]` (base64):

| Bytes | Meaning |
|---|---|
| `33 05 00` | downloaded and shown |
| `33 05 01` | failed (documented by ha-govee-pixel-light) |

Typical time from command to picture: one to two seconds.

## 5. Open questions

- Does it work on other curtains (H70B1, H70B3, H70B4, H70B5)?
- The pixel light also knows `61` instead of `58` in the head: a playlist of several files. Does the curtain know it too?
