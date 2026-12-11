# HTTPS & Zertifikate im Aufnahme-Client (Windows + Linux)

Der Client prüft TLS **immer** (kein „unsicher zulassen"). Es gibt nur zwei Fälle:

| Server-Zertifikat | Was ist zu tun? |
|---|---|
| **Öffentlich** (Let's Encrypt, Firmen-CA, echte Domain) | **nichts** – der Client nutzt den Zertifikatsspeicher des Systems (`truststore`), sonst `certifi` |
| **Eigene Smemo-CA** (`smemo.local`, private IP, `smemo-ca.crt`) | CA einmalig bekannt machen – wie beim Browser (Abschnitte unten) |

Hintergrund: Browser und Python nutzen **verschiedene** Speicher. Der Import in
„Vertrauenswürdige Stammzertifizierungsstellen" genügt dem Browser, der Client
liest – ohne weitere Einstellung – den System-Speicher ebenfalls (über
`truststore`). Fehlt `truststore`, greift `certifi` (nur öffentliche CAs).

Drei Wege für eine eigene CA (einer genügt):

* **A – System-Speicher** (empfohlen, wirkt wie beim Browser, ohne Client-Einstellung)
* **B – CA-Datei im Client** (`smemo-client trust`, oder `SMEMO_CA_BUNDLE`)
* **C – Einrichtungsdialog**: Feld „CA-Datei" in den Client-Einstellungen

---

## A) Windows: CA im System-Speicher installieren

**Weg 1 – Doppelklick (wie im Browser):** `smemo-ca.crt` doppelklicken →
*Zertifikat installieren* → **Aktueller Benutzer** → *Alle Zertifikate in folgendem
Speicher speichern* → **Vertrauenswürdige Stammzertifizierungsstellen** → Fertig.

**Weg 2 – PowerShell** (ohne Admin, für den aktuellen Benutzer):

```powershell
certutil -user -addstore -f Root "C:\Pfad\zu\smemo-ca.crt"
```

Für alle Benutzer (Admin-Konsole): `certutil -addstore -f Root "…\smemo-ca.crt"`.

**Prüfen, ob die CA angekommen ist:**

```powershell
certutil -user -store Root | findstr /i "Smemo"
```

**Danach:** laufenden Client beenden und neu starten (der Speicher wird beim
Verbindungsaufbau gelesen).

> Hinweis Firefox: nutzt einen eigenen Speicher (Einstellungen → Datenschutz &
> Sicherheit → Zertifikate → Zertifikate anzeigen → Importieren).

## A) Linux: CA im System-Speicher installieren

**Debian/Ubuntu** (`.crt` = PEM):

```bash
sudo cp smemo-ca.crt /usr/local/share/ca-certificates/smemo-ca.crt
sudo update-ca-certificates
```

**RHEL/Fedora/CentOS:**

```bash
sudo cp smemo-ca.crt /etc/pki/ca-trust/source/anchors/smemo-ca.crt
sudo update-ca-trust
```

**Prüfen:**

```bash
openssl verify -CAfile /etc/ssl/certs/ca-certificates.crt certs/server.crt   # "OK"
# oder: ist die CA im Bundle?
awk -v cmd='openssl x509 -noout -subject' '/BEGIN/{close(cmd)};{print | cmd}' \
  /etc/ssl/certs/ca-certificates.crt | grep -i smemo
```

**Danach:** Client neu starten. Unter Linux liest `truststore` denselben Store wie
`curl`; Firefox/Chromium (NSS) können einen eigenen Speicher haben.

> Kein Root-Recht? Dann Weg **B** oder **C** verwenden – ganz ohne Systemeingriff.

---

## B) CA-Datei direkt im Client hinterlegen (Windows + Linux)

Der Befehl baut ein **Kombi-Bundle** (öffentliche Wurzeln aus `certifi` **plus**
deine `smemo-ca.crt`) und trägt es in `recorder.json` ein. So bleiben öffentliche
Zertifikate weiterhin gültig – auch wenn der Server später umgestellt wird.

```powershell
# Windows
& "$env:LOCALAPPDATA\SmemoRecorder\.venv\Scripts\smemo-client.exe" trust --ca "C:\Pfad\zu\smemo-ca.crt"
```

```bash
# Linux (venv des Clients aus installer/install.sh)
~/.local/share/SmemoRecorder/venv/bin/smemo-client trust --ca ./certs/smemo-ca.crt
# alternativ, wenn smemo-client im PATH liegt (pip/pipx):
smemo-client trust --ca ./certs/smemo-ca.crt
```

Ausgabe nennt Bundle und Konfigurationsdatei:

```text
Kombi-Bundle (öffentliche CAs + eigene CA): C:\Users\…\AppData\Roaming\Smemo\ca-bundle.pem
Eingetragen in: C:\Users\…\AppData\Roaming\Smemo\recorder.json
```

Entfernen (zurück zu System-/Standardzertifikaten):

```bash
smemo-client trust --clear
```

**Alternativ per Umgebungsvariable** (z. B. für Server/Skripte) – muss ein
PEM-Bundle sein, das die Smemo-CA enthält:

```powershell
setx SMEMO_CA_BUNDLE "C:\Pfad\zu\ca-bundle.pem"     # Windows
```
```bash
export SMEMO_CA_BUNDLE=/pfad/zu/ca-bundle.pem      # Linux (dauerhaft: ~/.bashrc)
```

## C) Im Client-Dialog eintragen

*Einstellungen* (bzw. erster Start) → Zeile **„CA-Datei"** → *Datei wählen …*.
Leer lassen = öffentliche Zertifikate (System-Speicher). Der gespeicherte Pfad
landet ebenfalls in `recorder.json` (`ca_bundle`).

---

## Verbindung prüfen (ohne Oberfläche)

```powershell
# Windows
& "$env:LOCALAPPDATA\SmemoRecorder\.venv\Scripts\smemo-client.exe" health `
    --api https://smemo.local:8443 --token <ZUGANGS-TOKEN>
```
```bash
# Linux
smemo-client health --api https://smemo.local:8443 --token <ZUGANGS-TOKEN>
```

Erwartet: JSON mit `"status": "ok"`. Optional `--ca-bundle <pfad>` für einen
einmaligen Test ohne gespeicherte Einstellung.

## Fehlermeldungen deuten

| Meldung (Auszug) | Bedeutung / Lösung |
|---|---|
| `unable to get local issuer certificate` | CA unbekannt → Abschnitt A, B oder C |
| `Hostname mismatch … not valid for 'smemo.local'` | Zertifikat passt nicht zur Adresse → in der Server-Adresse den Namen aus dem Zertifikat nutzen (nicht die IP) oder die IP in Caddyfile **und** Zertifikat (`--ip`) aufnehmen |
| `certificate has expired` | Zertifikat abgelaufen → auf dem Server neu ausstellen (`python -m app.certificates --force`), Caddy neu erzeugen |
| `Connection refused` / `timed out` | kein TLS-Problem: Port/Bind/Firewall prüfen (`ss -ltnp \| grep 8443`) |
| `CA-Datei nicht gefunden` | Pfad im Feld `ca_bundle`/`SMEMO_CA_BUNDLE` prüfen |

## Wo liegt was?

| Datei | Windows | Linux |
|---|---|---|
| Client-Programm (venv) | `%LOCALAPPDATA%\SmemoRecorder\.venv` | `~/.local/share/SmemoRecorder/venv` |
| Einstellungen `recorder.json` | `%APPDATA%\Smemo\recorder.json` | `$XDG_CONFIG_HOME/smemo/recorder.json` (sonst `~/.config/smemo/…`) |
| Kombi-Bundle | `%APPDATA%\Smemo\ca-bundle.pem` | `~/.config/smemo/ca-bundle.pem` |

Die Zertifikatsseite des **Servers** (CA erzeugen, Caddy, LAN-Freigabe) steht in
`smemo-docker/docs/TLS.md` bzw. im README des Server-Projekts.
