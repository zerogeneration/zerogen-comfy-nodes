"""ZeroGen Nodes: run ZeroGen models from ComfyUI, and load and save Library assets.

V3 only: `comfy_entrypoint()` returns the extension, and no `NODE_CLASS_MAPPINGS` is defined,
because ComfyUI skips the entrypoint when both exist.
"""

from comfy_api.latest import ComfyExtension

from .zerogen_comfy_nodes import host

WEB_DIRECTORY = "./web"

# Routes and the user hook must be in place before ComfyUI's server starts, which is after
# it imports the pack.
host.setup()

from .zerogen_comfy_nodes import nodes  # noqa: E402  after setup, which the nodes rely on


class ZeroGenExtension(ComfyExtension):
    async def get_node_list(self):
        return list(nodes.NODES)


async def comfy_entrypoint() -> ComfyExtension:
    return ZeroGenExtension()
