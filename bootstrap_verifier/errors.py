"""Exception types used by the bootstrap verifier."""


class BootstrapVerifierError(Exception):
    """Base class for expected verifier input or execution failures."""


class TransformLookupError(BootstrapVerifierError):
    """A finite transformation table has no row for the supplied inputs."""

    def __init__(self, stage_id: str, required: tuple[str, ...], input_hashes: tuple[str, ...]):
        self.stage_id = stage_id
        self.required = required
        self.input_hashes = input_hashes
        details = ", ".join(f"{name}={digest}" for name, digest in zip(required, input_hashes))
        super().__init__(
            f"stage {stage_id!r} has no finite table row for inputs: {details}"
        )


class MissingArtifactError(BootstrapVerifierError):
    """A generation snapshot does not contain an artifact required by a stage."""

    def __init__(self, stage_id: str, artifact_id: str, generation: int | None = None):
        self.stage_id = stage_id
        self.artifact_id = artifact_id
        self.generation = generation
        at = f" at generation {generation}" if generation is not None else ""
        super().__init__(f"stage {stage_id!r} requires artifact {artifact_id!r}{at}, but it is absent")


class CanonicalizationError(BootstrapVerifierError):
    """A release normalizer could not project a raw artifact to public bytes."""


class GraphValidationError(BootstrapVerifierError):
    """The stage dependency graph is invalid."""


class SeedValidationError(BootstrapVerifierError):
    """A seed or comparison request is invalid."""


class VerificationLimitError(BootstrapVerifierError):
    """Simulation exceeded its explicit safety limit before a cycle was found."""
