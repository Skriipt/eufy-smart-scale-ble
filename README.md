# Eufy Smart Scale BLE

<p>
  <img src="./assets/readme/hero.svg" width="100%" alt="Eufy Smart Scale BLE: your weigh-in, at home in Home Assistant. A local Bluetooth path connects your scale to your smart home.">
</p>

[![Tests](https://github.com/Skriipt/eufy-smart-scale-ble/actions/workflows/tests.yml/badge.svg)](https://github.com/Skriipt/eufy-smart-scale-ble/actions/workflows/tests.yml)
· [HACS custom integration](#installation)
· [Home Assistant 2026.8+](https://www.home-assistant.io/)
· [MIT](LICENSE)

Bring compatible Eufy scale measurements into **Home Assistant over local Bluetooth**.
No Eufy account, cloud API, or vendor credentials required. No YAML setup.

**[Check your model](#compatibility) · [Install](#installation) · [First weigh-in](#first-weigh-in) · [Get help](#troubleshooting)**

## From a weigh-in to useful entities

**Scale → Bluetooth adapter or compatible ESPHome proxy → Home Assistant**

The integration exposes the measurements your model can provide, separates live
readings from completed weigh-ins, and keeps completed measurements available
while the scale sleeps.

| In Home Assistant | What you get |
|---|---|
| **Measurements** | Completed and real-time weight (kg), impedance (Ω), heart rate (bpm), battery (%), and last measurement — depending on your model. |
| **Local estimates** | Experimental body-composition values, calculated from a complete weight-and-impedance pair and your profile. |
| **Diagnostics** | Packet status with parser and measurement-session information. |

Available entities depend on your model and enabled options.
See [measurements and options](#measurements-and-options).

> [!IMPORTANT]
> Requires **Home Assistant 2026.8.0+** and a working Bluetooth adapter or
> compatible ESPHome Bluetooth proxy. **P3/T9150 is hardware-verified by this
> project.** The other seven models use compatible public protocol implementations
> and await project hardware verification.

## Compatibility

Weight support does not imply support for impedance or body composition.
**Verified** means tested on project-owned hardware. **Upstream validated** means
implemented from compatible public sources, without project hardware testing.

| Model | Weight | Other measurements | Body composition |
|---|---|---|---|
| **P3 / T9150** | **Verified** | **Verified impedance, heart rate** | Experimental, requires a saved profile |
| A1 / T9120 | Upstream validated | Impedance, battery | Experimental opt-in |
| C20 / T9130 | Upstream validated | Impedance, heart rate | Experimental opt-in |
| Smart Scale / T9140 | Upstream validated | Battery; experimental impedance, off by default | Experimental opt-in |
| C1 / T9146 | Upstream validated | Impedance, battery with **Extended metrics** | Experimental opt-in |
| P1 / T9147 | Upstream validated | Impedance, battery with **Extended metrics** | Experimental opt-in |
| P2 / T9148 | Upstream validated | None | Unsupported |
| P2 Pro / T9149 | Upstream validated | Heart rate | Unsupported |

The [full support matrix](docs/support-matrix.md) lists discovery names, transports,
and capability notes. [Protocol sources](docs/protocol-sources.md) documents the
evidence behind non-P3 support. Experimental capabilities require caution or an
explicit opt-in; unsupported capabilities are not exposed.

## Installation

### HACS

Add this integration as a **custom repository** in HACS:

1. Open **HACS → Integrations → menu → Custom repositories**.
2. Add the URL below with **Integration** as the category.
3. Open **Eufy Smart Scale BLE**, select **Download**, and restart Home Assistant.

```text
https://github.com/Skriipt/eufy-smart-scale-ble
```

<details>
<summary>Manual installation</summary>

Download `eufy_smart_scale_ble.zip` from the [latest release](https://github.com/Skriipt/eufy-smart-scale-ble/releases/latest)
and extract it into the Home Assistant configuration directory. You can also
copy the entire `custom_components/eufy_smart_scale_ble` directory from the
repository. In either case, check that this file exists:

```text
/config/custom_components/eufy_smart_scale_ble/manifest.json
```

Restart Home Assistant after copying or replacing the files.

</details>

**Upgrading from 0.3.x** keeps your scale and existing profile. Earlier versions
could save example profile values when changing other options. Check the saved
profile under **Configure** before relying on calculated values.

<details>
<summary>Upgrading from 0.2.x — one-time re-add required</summary>

Version 0.3.0 changed the integration domain from `eufy_p3_ble` to
`eufy_smart_scale_ble`. Home Assistant cannot safely rewrite an existing config
entry to the new domain.

1. Remove the existing **Eufy Smart Scale P3 BLE** config entry.
2. Update through HACS or replace the manually installed files.
3. Delete `/config/custom_components/eufy_p3_ble` if it is still present.
4. Restart Home Assistant and add **Eufy Smart Scale BLE** again.
5. Re-enter any body-composition profile options you used previously.

Entity registry entries may be recreated because the integration domain changed.

</details>

## First weigh-in

1. **Wake the scale** by stepping on it briefly.
2. Open **Settings → Devices & services** and confirm the discovered
   **Eufy Smart Scale BLE** integration.
3. **Complete a weigh-in.** For impedance, stand barefoot on all electrodes until
   the scale finishes its analysis.

If discovery does not appear, choose **Add integration**, search for
**Eufy Smart Scale BLE**, and select a currently discovered scale.

If Home Assistant's official **EufyLife** integration also discovers the same
scale, remove or ignore that entry to avoid duplicate devices and sensors.
For GATT models, two clients trying to connect at once can compete for the same
scale or proxy connection and cause missed measurements.

## Measurements and options

### Live readings and completed measurements

Live weight changes during a weigh-in. Completed weight updates when the session
finishes. Calculated body-composition values require a final weight and usable
impedance from the **same session**. A weight-only session does not reuse older
impedance, and a partial session leaves previous estimates in place.

<details>
<summary>Session matching and Bluetooth behavior</summary>

Measurement phases and a **30-second window** correlate weight and impedance.
A changed final weight starts a new session. Impedance received with a live
weight carries over only if that weight matches the final weight. Reloading
the integration keeps an unfinished measurement within its original time window.

Models with sufficient advertisement data are handled passively. Short-lived
GATT connections are used only for models or optional metrics that require them.
Advertisements work through proxies without active connection support. **GATT
requires a connectable adapter or proxy**. Live and status entities follow
Bluetooth availability. Completed measurements remain available while the scale
sleeps.

For scales using GATT, the integration checks Home Assistant's local Bluetooth
history every two seconds for fresh connectable advertisements. This catches
repeat wake-ups even when the advertised bytes stay the same. The check reads
existing timestamps without requesting a new scan. Only recent sightings can
trigger a connection.

Connection attempts are rate limited. Setup and the established connection
each have a 30-second limit. After a live weigh-in finishes, the connection
normally closes within five seconds. The T9140 can wait for requested impedance,
and a new live reading can resume the session within its original limit.
An opening final result alone never starts the short timer. Disconnect cleanup
has a separate five-second timeout. Unloading stops the checks and connection work.

P3 parsing tracks packet counters and phase progression across entry reloads
until Home Assistant restarts. A new pairing can use a recent discovery packet.
Reloading an existing entry does not turn Bluetooth history into a new weigh-in.
On models without a reliable counter, conflicting payloads in the same
advertisement are skipped. A previously unseen stored GATT result can still
look like a legitimate final-only reading. See the [support matrix](docs/support-matrix.md)
for hardware limitations.

</details>

### Experimental body composition

Open **Settings → Devices & services → Eufy Smart Scale BLE → Configure**.
Choose **Calculation profile → Set up or edit profile**, save the device options,
then enter the profile details. Use **Remove saved profile** to clear those
details and stop calculating estimates. One profile applies to every weigh-in
on that scale. The integration does not identify individual users.

With a supported model, usable impedance, a completed same-session measurement
pair, and the required profile fields, local calculations can provide BMI, body
fat percentage and mass, lean body mass, muscle mass, bone mass, body water,
basal metabolic rate, visceral fat, protein, skeletal muscle mass, subcutaneous
fat, body age, and body type.

The algorithm is calibrated primarily against **P3/T9150**. P3 calculations
start once a profile and complete measurement are available. Supported
cross-model calculations require an additional opt-in.
The latest complete measurement pair is stored locally, so changing your profile
can recalculate estimates without another weigh-in.

> [!WARNING]
> Body-composition values are experimental estimates, not medical measurements.
> Do not use them for diagnosis or medical decisions. P2 and P2 Pro do not expose
> impedance or body composition; their composition field is intentionally kept
> opaque because the evidence does not support interpreting it as impedance.

<details>
<summary>Which options does my model need?</summary>

- **C1/T9146 and P1/T9147:** enable **Extended metrics** for GATT impedance and
  battery. Experimental body composition also requires this option.
- **Smart Scale/T9140:** experimental impedance and body composition are separate
  opt-ins because firmware and characteristic variants exist.
- **A1/T9120 and C20/T9130:** experimental cross-model body composition requires
  explicit opt-in.
- **P2/T9148 and P2 Pro/T9149:** impedance and body composition are unavailable.

</details>

## Privacy and diagnostics

Parsing and body-composition calculations run **locally in Home Assistant**.
The integration does not contact Eufy's cloud or request an account or credentials.
Home Assistant's standard integration diagnostics exclude Bluetooth addresses,
raw packets, measurements, profile fields, and precise measurement timestamps.

**Before opening a public issue, review every attachment for personal data.** Use
standard diagnostics; do not share raw captures, Bluetooth addresses, personal
measurements, profiles, or screenshots containing them.

<details>
<summary>Local storage, retention, and Bluetooth identity</summary>

- Profile data stays in the Home Assistant config entry and is not copied into
  calculated sensor attributes. Measurement values and input timestamps are
  visible in entity state and may be retained by Recorder and backups.
- The latest complete weight-and-impedance pair is stored with owner-only
  permissions and removed when the config entry is deleted. Removing a
  calculation profile alone keeps the measurement pair. Existing files get
  those permissions on their next write. Historical Recorder data, old profile
  attributes, and backups are not erased by this change.
- Pending session values and the last GATT result can survive a reload in
  memory to match related packets and recognize repeats. Removing the entry
  or restarting Home Assistant clears this in-memory history.
- Standard diagnostics contain only model, protocol, capability, parser/session,
  and connection metadata.
- Advertisements are checked against the configured address and, when available,
  model name. GATT requires the expected notification characteristic. BLE identity
  is not cryptographically authenticated; a nearby attacker able to spoof these
  properties can still forge plausible data.
- Advanced protocol capture is disabled by default, limited to 100 in-memory
  frames, cleared on reload or restart, and excluded from standard diagnostics.

</details>

## Troubleshooting

<details>
<summary>The scale is not discovered or is missing from manual setup</summary>

Wake it, keep it near a Home Assistant Bluetooth adapter or proxy, and check its
discovery name in the [support matrix](docs/support-matrix.md). Inspect Home
Assistant's Bluetooth diagnostics while the scale is awake. Manual setup lists
only supported scales that are currently discovered.

</details>

<details>
<summary>Weight updates, but body composition is missing or unchanged</summary>

Check that the model supports impedance, enable the required experimental or
extended options, complete the profile, and perform a barefoot measurement that
reaches final impedance. Partial and weight-only sessions leave previous
calculated values in place. For C1/P1 impedance and battery, enable
**Extended metrics**.

</details>

<details>
<summary>Duplicate devices appear, or the integration does not load</summary>

For duplicates, remove or ignore the official EufyLife entry for the same scale.
For loading problems, confirm Home Assistant **2026.8.0+** and check that
`manifest.json` is directly at
`/config/custom_components/eufy_smart_scale_ble/manifest.json`.

</details>

<details>
<summary>Enable debug logging</summary>

Temporarily add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.eufy_smart_scale_ble: debug
```

Restart Home Assistant, reproduce the problem, and review the log. Remove the
debug configuration afterwards. Review all attachments for personal data before
posting publicly.

</details>

## Help verify a model

Have a scale other than P3? Follow the [privacy-safe verification guide](docs/model-verification.md)
and report which capabilities work through the [issue tracker](https://github.com/Skriipt/eufy-smart-scale-ble/issues).
Reproducible hardware reports help turn upstream support into verified support.

<details>
<summary>Contributing and local development</summary>

```bash
python -m pip install -e '.[test]'
ruff format --check .
ruff check .
mypy
pytest --cov=custom_components/eufy_smart_scale_ble --cov-branch
```

All committed BLE fixtures must be synthetic. Never commit raw captures,
Bluetooth addresses, or personal measurement/profile data.

</details>

---

[Release notes](CHANGELOG.md) · [Protocol sources](docs/protocol-sources.md) · [MIT License](LICENSE)

An independent community project, unaffiliated with Eufy or Anker Innovations.
