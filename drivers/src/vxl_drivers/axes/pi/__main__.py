import logging

from .e665 import PIE665Axis

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    log = logging.getLogger(__name__)
    ax = PIE665Axis("pi_z", travel_um=400.0, enable_servo=False)
    try:
        log.info("IDN: %s  SN: %s", ax.idn, ax.serial_number)
        log.info("servo: %s  position: %.4f µm  voltage: %.3f V", ax.servo, ax.position, ax.voltage)
    finally:
        ax.dispose()
