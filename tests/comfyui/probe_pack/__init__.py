"""A test-only ComfyUI pack that reaches into ZeroGen Nodes from inside a running prompt: which
ComfyUI user queued it, and the prompt's shared ZeroGen client. CI loads it beside the pack."""

from __future__ import annotations

import asyncio
import sys

from comfy_api.latest import ComfyExtension, io


def _host():
    for name, module in sys.modules.items():
        if name.endswith(".zerogen_comfy_nodes.host"):
            return module
    raise RuntimeError("ZeroGen Nodes isn't loaded")


class ZeroGenProbe(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Probe",
            category="ZeroGen/testing",
            inputs=[io.String.Input("label")],
            outputs=[],
            is_output_node=True,
            not_idempotent=True,
        )

    @classmethod
    async def execute(cls, label: str) -> io.NodeOutput:
        host = _host()
        prompt_id = host.running_prompt_id()
        user = host.prompt_user(prompt_id)
        async with host.pack().prompt_clients.lease(prompt_id, user) as client:
            me = await client.me()
            await asyncio.sleep(1)  # hold the lease while the other probe runs
            report = {
                "label": label,
                "user": user,
                "organization": me.organization.id,
                "client": id(client),
            }
        return io.NodeOutput(ui={"zerogen_probe": [report]})


class ProbeExtension(ComfyExtension):
    async def get_node_list(self):
        return [ZeroGenProbe]


async def comfy_entrypoint() -> ComfyExtension:
    return ProbeExtension()
