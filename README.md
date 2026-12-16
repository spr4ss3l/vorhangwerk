# Vorhangwerk

**Put your own pictures and GIF films on Govee curtain lights over Wi-Fi – no Bluetooth, no phone next to the curtain.**

The curtain downloads the picture straight from your computer over your home network. Only a short "fetch this
address" command goes through Govee's servers, never the picture itself. Spliced curtains work as one big screen.

Sister project of [Kugelwerk](https://github.com/spr4ss3l/kugelwerk) (Govee ball lights).

## Try it

You need Python 3.10 or newer and a curtain that is set up in the Govee app.

```
pip install pillow cryptography
python vorhangwerk.py login                                  # once, with your Govee account
python vorhangwerk.py devices
python vorhangwerk.py send santa.gif --panels 3              # three spliced curtains = 90 x 32 LEDs
python vorhangwerk.py send logo.png --device "Living room"   # a single picture, one curtain
```

After a few seconds it says `On the curtain.` – that is the curtain's own answer. The picture stays until something
else is shown.

- PNG, JPG, GIF, WebP, animated or not. Simple figures in strong colours on black look best.
- Films: up to 100 pictures, every picture keeps its own duration. Longer films lose pictures evenly, not time.
- `--fit cover` fills the whole curtain, `--no-mirror` if your model shows everything mirrored.
- `--panel 20x26` sets the LEDs of one curtain if yours is not a H70B6.
- `python vorhangwerk.py --selftest` checks the encoders and sends nothing.

## Please know before you log in

- This uses the **unofficial interface of the Govee app**. Govee can change it at any time. Use at your own risk.
- It only ever sends one kind of command (`ptUrl`), and only to curtains (H70B…) in your own account.
- The password is typed by you, used once and **not stored**. Govee may ask for a code it sends by e-mail.
- The access it gets is stored in `.vorhangwerk.json` in your home folder. **Treat this file like a password.**
  `python vorhangwerk.py forget` deletes it.

## What is tested

| | |
|---|---|
| Govee **H70B6**, three spliced (90 × 32) | still picture, GIF films up to 100 pictures / 103 KB – December 2026 |
| Other H70B… models | not tested, reports welcome |

The method and the encoders were tested on real curtains as part of my own home server. This stand-alone script is
the same code in one file. It was checked against a simulated curtain, so if something goes wrong at `login`, please open an issue
(without your account data).

## Trouble

- **"it never reached this computer"** – the curtain must be able to open a port on your computer. Allow Python in
  the firewall for private networks, use the same network (no guest Wi-Fi), or set `--host` and `--port` yourself.
- **"refused the connection"** – run `login` again.
- **The LAN API does not help here:** in my tests it ignored `ptUrl` in every form.

## Files

| File | |
|---|---|
| `vorhangwerk.py` | the whole tool in one file |
| [`PROTOCOL.md`](PROTOCOL.md) | how it works: command, file format, answer |

## Credits

[dtbell91/ha-govee-pixel-light](https://github.com/dtbell91/ha-govee-pixel-light) uses the same method for the H8630
pixel light and explains the command header and the answer.
[smokkelaar/govee-individual-led-control](https://github.com/smokkelaar/govee-individual-led-control) decoded the
curtain's picture format over Bluetooth. The login follows
[homebridge-govee](https://github.com/homebridge-plugins/homebridge-govee). Thank you!

Not affiliated with or endorsed by Govee. "Govee" is a trademark of its owner and is used only to say which lamps
this works with.

---

### Kurz auf Deutsch

Vorhangwerk zeigt eigene Bilder und GIF-Filme über WLAN auf Govee-Lichtervorhängen, ohne Bluetooth und ohne Handy
daneben. Einmal mit dem eigenen Govee-Konto anmelden (`login`), danach `send bild.gif --panels 3`. Der Vorhang holt
sich das Bild direkt vom Computer im Heimnetz, über Govee läuft nur der kurze Befehl. Das Passwort wird nicht
gespeichert, die Zugangsdatei bitte wie ein Passwort behandeln. Inoffiziell, Nutzung auf eigene Gefahr.

Made by **Sprassel** · MIT licence
