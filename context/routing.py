from engineering_intelligence.domain.models import (
    Classification,
    ContextRequest,
    ModelRoute,
    Principal,
)


class ModelRouter:
    def route(
        self,
        principal: Principal,
        request: ContextRequest,
        highest_classification: Classification,
        estimated_tokens: int,
    ) -> ModelRoute:
        external_allowed = highest_classification.rank <= Classification.CONFIDENTIAL.rank
        complex_task = request.profile.value == "verification" or estimated_tokens > 24_000

        if highest_classification == Classification.RESTRICTED:
            return ModelRoute(route="local", reason="Restricted context requires private execution", external_allowed=False)
        if complex_task and principal.model_class == "external" and external_allowed:
            return ModelRoute(route="frontier", reason="Complex cross-artifact reasoning", external_allowed=True)
        if complex_task:
            return ModelRoute(route="enterprise", reason="Complex task routed to approved enterprise model", external_allowed=False)
        return ModelRoute(route="enterprise", reason="Standard engineering task", external_allowed=external_allowed)
