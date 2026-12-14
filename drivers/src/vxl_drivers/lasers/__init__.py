"""Physical laser drivers. The modulator of a laser box lives with the lasers of that box."""

WAVELENGTH_MATCH_NM = 5.0
"""How far the wavelength that a laser reports may be from the configured one, in nm."""


def check_wavelength(laser: str, reported: float, configured: float) -> None:
    """Raise ``ValueError`` when ``laser`` reports a wavelength more than :data:`WAVELENGTH_MATCH_NM` from the
    configured one: the rig file names another laser."""
    if abs(reported - configured) > WAVELENGTH_MATCH_NM:
        raise ValueError(f"{laser} reports {reported:g} nm, but {configured:g} nm is configured")


__all__ = ["WAVELENGTH_MATCH_NM", "check_wavelength"]
