"""A test-only ComfyUI pack that reaches into ZeroGen Nodes from inside a running prompt: which
ComfyUI user queued it, the prompt's shared ZeroGen client, and a model ID input as the run nodes
declare it. CI loads it beside the pack."""

from __future__ import annotations

import asyncio
import sys

from comfy_api.latest import ComfyExtension, io


def _pack_module(name: str):
    for loaded, module in list(sys.modules.items()):
        if loaded.endswith(f".zerogen_comfy_nodes.{name}"):
            return module
    raise RuntimeError("ZeroGen Nodes isn't loaded")


def _host():
    return _pack_module("host")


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


class ZeroGenModelProbe(io.ComfyNode):
    """A model ID input as the run nodes declare it: a string the pack's picker fills."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        # ComfyUI may load this pack before ZeroGen Nodes (directory order isn't sorted on
        # Linux), so the schema can't reach into it. The test checks the key is models.PICKER.
        return io.Schema(
            node_id="ZeroGenTest_Model",
            category="ZeroGen/testing",
            inputs=[io.String.Input("model_id", extra_dict={"zerogen_model_picker": "image"})],
            outputs=[],
            is_output_node=True,
            not_idempotent=True,
        )

    @classmethod
    def validate_inputs(cls, model_id: str) -> bool | str:
        return _pack_module("models").check_model_id(model_id)

    @classmethod
    def execute(cls, model_id: str) -> io.NodeOutput:
        return io.NodeOutput(ui={"zerogen_model": [model_id]})


class ProbeExtension(ComfyExtension):
    async def get_node_list(self):
        return [ZeroGenProbe, ZeroGenModelProbe]


async def comfy_entrypoint() -> ComfyExtension:
    return ProbeExtension()
