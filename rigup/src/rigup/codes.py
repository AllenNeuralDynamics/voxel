"""The codes of the issues that rigup reports."""

from vxlib.issues import IssueCode


class BuildIssueCode(IssueCode):
    """Why a device of the rig did not build or start. Each blocks that device."""

    BUILD_IMPORT = (
        "build.import",
        "The configured `target` could not be imported, or it is not a concrete class of the expected type.",
    )
    BUILD_INSTANTIATION = (
        "build.instantiation",
        "The constructor raised an error with the configured `init` arguments. The detail holds the traceback.",
    )
    BUILD_DEFAULTS = (
        "build.defaults",
        (
            "A property in `defaults` could not be set after the device was built. The message names the property and"
            " value."
        ),
    )
    BUILD_DEPENDENCY = (
        "build.dependency",
        "A device that `init` refers to did not build, or its type does not fit the constructor argument.",
    )
    BUILD_CIRCULAR = (
        "build.circular",
        "The device belongs to a cycle of references between the `init` arguments of devices.",
    )
    BUILD_INTERNAL = (
        "build.internal",
        "An unexpected error stopped a build worker. The devices of that group share the traceback in the detail.",
    )
    BUILD_PROPERTIES = (
        "build.properties",
        "Reading the device's first property values failed, so the node closed the device.",
    )


class ConfigIssueCode(IssueCode):
    """Checks of a rig's configuration, made before any device builds."""

    RIG_DUPLICATE_ID = "rig.duplicate_id", "Two components of the rig share an ID."
    RIG_CROSS_NODE_REFERENCE = (
        "rig.cross_node_reference",
        "A device's `init` refers to a device that runs in another process.",
    )
    RIG_REMOTE_NODE_ADDRESS = "rig.remote_node_address", "A remote node has no address."


__all__ = ["BuildIssueCode", "ConfigIssueCode"]
