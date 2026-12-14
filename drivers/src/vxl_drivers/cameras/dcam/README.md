# Hamamatsu DCAM cameras

Install Hamamatsu’s DCAM-API runtime and the module for your camera on the computer connected to it.
Close HCImage and any other application using the camera. DCAM discovers cameras once per process,
so connect and power on the camera before starting Voxel on that computer.

Use the number after `S/N:` in the camera’s DCAM `CAMERAID` as the serial in `rig.yaml`.

```yaml
devices:
  camera:
    target: vxl_drivers.cameras.dcam.HamamatsuCamera
    init:
      serial: "303083"
```

If DCAM is installed in a custom location, set `DCAMAPI_DLL` to the runtime library file.
If the camera does not report its pixel size, set `init.pixel_size_um` in micrometres for both axes.

## ORCA-Flash4.0 V3

Hardware checks used a C13440-20CU over USB 3 with camera firmware 4.31.B, DCAM module 26.11.4322,
and USB driver 1.2.6. [Hardware tests](../../../../tests/cameras/dcam/test_hardware.py)

- In `AREA` mode, exposure and readout determine the frame rate. At readout speed 2, full-frame rates
  measured 40 fps in MONO16, 53 fps in MONO12, and 80 fps in MONO8.
- Use `PROGRESSIVE` for single-view light-sheet acquisition. It supports 1×1 binning. `SPLIT VIEW`
  and `DUAL LIGHT SHEET` produce two views per frame, which this driver cannot acquire.

### Trigger one frame from Python

Use `software_trigger()` on a camera you open directly. Fire the trigger before calling the blocking
`grab_frame_owned()`. In controller-managed preview and batch capture, a pending grab can keep the
trigger queued on the same device worker.

```python
import time

from vxl_core.devices.camera import TriggerMode
from vxl_drivers.cameras.dcam import HamamatsuCamera

camera = HamamatsuCamera(device_id="camera", serial="303083")
try:
    camera.hardware_trigger_source = "SOFTWARE"
    camera.start(trigger_mode=TriggerMode.ON)
    time.sleep(0.5)  # The ORCA-Flash4.0 V3 can miss triggers during the first half-second.
    camera.software_trigger()
    frame = camera.grab_frame_owned()
finally:
    camera.dispose()
```
