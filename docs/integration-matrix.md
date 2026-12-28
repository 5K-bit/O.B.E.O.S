# OBEOS Integration Matrix

OBEOS v0.9 cannot leave draft status until the automated matrix passes and the manual hardware/VM gates have fresh evidence.

## Automated gates

- Ubuntu Python 3.11: DAISE cutover, contracts, existing DAISE regression, Thoughtglass, automated/surface/integration verification.
- Windows Python 3.11: same core matrix.
- Canonical child components: MaxPayne, Nightwatch, EarthGlass, BlackForge, 3000 test suites from pinned submodules/canonical repositories.
- Full OBEOS verification after all preceding jobs pass.
- Recursive public submodule status must contain no uninitialized (`-`) or drifted (`+`) entries.

Current automated status for the stabilization branch: **PASS**. Ubuntu, Windows, public child components, full OBEOS verification, and public gitlink integrity are green on the repaired v0.9 stabilization revision.

## Manual/runtime gates

- Kubuntu 24.04 LTS UEFI VM boots the installer media.
- KDE Plasma + SDDM are present; XFCE/Xubuntu are absent from the shipping session.
- Blackfong Workspace, Thoughtglass, DAISE, Event API and MaxPayne health aggregation start on the installed guest.
- Nightwatch publishes a task event through Event Contract v1 and the event appears in the OBEOS event spine.
- After a reboot of the installed guest, `systemctl is-active obeos-event-api` says `active` and `3000 health` exits 0, without a camera.
- 3000 publishes a bounded synthetic/safe test event without requiring a real camera for acceptance. Run `3000 publish-test` (the Linux install and `hub_server.ps1 -Install` set `OBEOS_EVENT_URL`); exit 0 means the Event API accepted it. Record the printed `event_id` and find it in the OBEOS event spine.
- Telegram/cloud private deployment smoke test passes.
- Legion/Thoughtglass client can read system state over the existing private path.

## Merge rule

OBEOS follow-up PR #7 (`Complete OBEOS v0.9 integration stabilization`) and Blackfong-Installer PR #7 remain draft until the applicable runtime evidence above is recorded. A passing static installer workflow or automated OBEOS workflow alone is not sufficient evidence for the UEFI VM, private cloud/Telegram, or real Legion client gates.
