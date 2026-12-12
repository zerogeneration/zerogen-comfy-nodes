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


class ZeroGenRunProbe(io.ComfyNode):
    """A run through the pack's engine, as a run node makes one, on the stub. `nonce` isn't
    part of the request: changing it misses ComfyUI's cache, as an eviction or restart would,
    so the journal decides."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Run",
            category="ZeroGen/testing",
            inputs=[
                io.String.Input("label"),
                io.Int.Input("take", default=1),
                io.Float.Input("delay", default=0.0),
                io.Int.Input("nonce", default=0),
            ],
            outputs=[],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
            not_idempotent=True,
        )

    @classmethod
    async def execute(cls, label: str, take: int, delay: float, nonce: int) -> io.NodeOutput:
        body = {"model": "stub/still-1/generate", "prompt": label, "test": {"delaySeconds": delay}}
        async with _host().node_session(cls.hidden.unique_id) as session:
            result = await session.run("image", body, take=take)
            report = {
                "user": session.user,
                "run_id": result.run.id,
                "status": result.run.status,
                "reused": result.reused,
            }
        return io.NodeOutput(ui={"zerogen_run": [report]})


class ZeroGenSubmitProbe(io.ComfyNode):
    """Submits a run through the pack's engine, as a run node in submit mode does, on the stub,
    with a delay a run node can't ask for. Its output is a run node's `run`."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Submit",
            category="ZeroGen/testing",
            inputs=[io.String.Input("label"), io.Float.Input("delay", default=0.0)],
            outputs=[io.Custom("ZEROGEN_RUN").Output("run")],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, label: str, delay: float) -> io.NodeOutput:
        body = {"model": "stub/still-1/generate", "prompt": label, "test": {"delaySeconds": delay}}
        async with _host().node_session(cls.hidden.unique_id) as session:
            result = await session.run("image", body, take=1, wait=False)
        return io.NodeOutput(_pack_module("outputs").RunHandle(result.run.id, "image"))


class ZeroGenUploadProbe(io.ComfyNode):
    """Uploads an IMAGE batch as a run node uploads its local inputs."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Upload",
            category="ZeroGen/testing",
            inputs=[io.Image.Input("images"), io.Int.Input("nonce", default=0)],
            outputs=[],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
            not_idempotent=True,
        )

    @classmethod
    async def execute(cls, images, nonce: int) -> io.NodeOutput:
        async with _host().node_session(cls.hidden.unique_id) as session:
            assets = await session.uploads(None).images(images)
        return io.NodeOutput(ui={"zerogen_assets": assets})


class ZeroGenKeyedNode(io.ComfyNode):
    """A node with a credential-named setting, as another pack might have."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Keyed",
            category="ZeroGen/testing",
            inputs=[io.String.Input("prompt", multiline=True), io.String.Input("api_key")],
            outputs=[],
            is_output_node=True,
        )

    @classmethod
    def execute(cls, prompt: str, api_key: str) -> io.NodeOutput:
        return io.NodeOutput()


class ZeroGenWorkflowProbe(io.ComfyNode):
    """The prompt's UI workflow as Save to Library would record it, named from this ComfyUI's
    own node definitions."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ZeroGenTest_Workflow",
            category="ZeroGen/testing",
            inputs=[io.Int.Input("nonce", default=0)],
            outputs=[],
            hidden=[io.Hidden.extra_pnginfo],
            is_output_node=True,
            not_idempotent=True,
        )

    @classmethod
    def execute(cls, nonce: int) -> io.NodeOutput:
        workflow = (cls.hidden.extra_pnginfo or {}).get("workflow")
        named, unnamed = _pack_module("provenance").named_workflow(
            workflow, _host().node_definition
        )
        report = {"workflow": named, "unnamed": unnamed}
        return io.NodeOutput(ui={"zerogen_workflow": [report]})


class ProbeExtension(ComfyExtension):
    async def get_node_list(self):
        return [
            ZeroGenProbe,
            ZeroGenModelProbe,
            ZeroGenRunProbe,
            ZeroGenSubmitProbe,
            ZeroGenUploadProbe,
            ZeroGenKeyedNode,
            ZeroGenWorkflowProbe,
        ]


async def comfy_entrypoint() -> ComfyExtension:
    return ProbeExtension()
