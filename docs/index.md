---
state: draft
---

# Voxel

Voxel is a platform for configuring and operating light-sheet microscopes. It brings instrument control, specimen preview, acquisition planning, data collection, and acquisition history into a coherent workflow, while providing reusable components for laboratories that need to extend or integrate it.

To try it without hardware, [open a simulated instrument](overview/first-run.md).

## Why Voxel?

### A Microscope Is a Coordinated System

A light-sheet microscope may combine cameras, illumination sources, stages, filter wheels, beam-routing devices, synchronization hardware, and storage. Preview and acquisition require these parts to be coordinated as an instrument rather than operated independently.

Vendor SDKs and communication protocols describe how to operate individual products. Operating an instrument also requires an understanding of the role each device plays and its relationship to the rest of the instrument. Successful communication with each device does not establish that coordination.

### Instruments Differ

Light-sheet microscopes vary in their devices, optical paths, synchronization schemes, and acquisition requirements. Software tied to one bill of materials or wiring arrangement is difficult to reuse when the instrument changes.

Some instruments can be operated from one computer. Others place cameras or other hardware on additional computers because of physical connections, vendor software, or the rate at which images must be captured and stored. Voxel must support both arrangements without treating them as different kinds of instruments.

The instrument description must capture meaningful physical relationships without embedding the assumptions of one instrument into every other configuration.

### Acquisition Needs Context

An acquisition produces more than image arrays. To understand the data later, a laboratory also needs to know what was requested, which instrument and settings were used, and what happened while the acquisition ran.

The acquisition record and image data may be stored separately, but Voxel keeps them connected.

## Project Values

- Ground abstractions in microscopy practice rather than generalizing from software structure alone.
- Respect differences between instruments without forcing each instrument into a separate application.
- Serve scientists and operators while remaining adaptable by instrument builders, driver authors, and laboratory developers.
- Keep instrument configuration and behavior inspectable so people can determine what the system intends to do, what it is doing, and why an operation failed or was rejected.
- Keep image data connected to the conditions and decisions that produced it, so it can be understood after the acquisition is over.

## Scope

Voxel focuses on configuring and operating light-sheet instruments, coordinating preview and acquisition, writing image data, and preserving acquisition history. It does not attempt to define a universal model for every microscope or laboratory experiment.

Voxel provides common ways to describe and operate light-sheet microscopes without pretending that all hardware is identical. Individual devices may retain specialized capabilities, and laboratories may build their own experimental workflows around Voxel.
