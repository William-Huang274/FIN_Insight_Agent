"""Opt-in model boundary; native tasks own identity, PostgreSQL owns concurrency."""
import asyncio
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, messages_from_dict, messages_to_dict
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.config import get_config

from . import openai_research as responses, model_choices as choices
from sec_agent.adapters.model_dispatch_store import amount, DispatchBlocked


@dataclass(frozen=True)
class TokenPrices:
    """Integer currency micros per million tokens; immutable dated price basis."""
    version: str
    model: str
    currency: str
    input_miss: int
    input_hit: int
    output: int

    def __post_init__(self):
        if not all((self.version, self.model, self.currency)):
            raise ValueError('price_identity_missing')
        for rate in (self.input_miss, self.input_hit, self.output):
            amount(rate)

    def responses_cost(self, usage, tier):
        if not isinstance(usage, dict):
            return None
        detail = usage.get('input_tokens_details') or {}
        if (asdict(self) != choices.price(self.model)
                or tier not in ('default', 'standard')):
            return None
        try:
            return choices.charge(self.model, usage['input_tokens'], detail['cached_tokens'],
                                  detail['cache_write_tokens'], usage['output_tokens'])
        except (ValueError, KeyError, TypeError):
            return None

    def cost(self, response):
        from .deepseek_structured_agents import _usage_audit_fields
        messages = [m for m in response.result if isinstance(m, AIMessage)]
        if len(messages) != 1:
            return None  # Do not undercount an unqualified multi-response handler.
        raw = messages[0]
        if self.model in choices.RATES:
            return self.responses_cost(raw.response_metadata.get('fin_openai_usage'),
                                       raw.response_metadata.get('service_tier'))
        if raw.response_metadata.get('fin_usage_fields_complete') is False:
            return None
        usage = _usage_audit_fields(raw)
        provider = raw.response_metadata.get('token_usage') or {}
        # Match the audit extractor's source precedence. A second source must
        # not disguise fields missing from the selected usage record as zero.
        selected = raw.usage_metadata if isinstance(raw.usage_metadata, Mapping) else provider
        if (not usage.get('usage_reported')
                or not any(selected.get(k) is not None for k in ('input_tokens', 'prompt_tokens'))
                or not any(selected.get(k) is not None for k in ('output_tokens', 'completion_tokens'))):
            return None
        counts = [usage.get(k) for k in ('cache_miss_tokens', 'cache_hit_tokens', 'output_tokens')]
        if any(type(n) is not int or n < 0 for n in counts):
            return None  # Known response, unknown cost: keep the reservation.
        numerator = sum(n * rate for n, rate in zip(counts, (self.input_miss, self.input_hit, self.output)))
        return (numerator + 999_999) // 1_000_000


class ModelDispatchGuard:
    def __init__(self, store, *, owner, budget, prices, reservation_micros, reservation_basis, delivery=False, serial=False,
                 authorize=None, sponsored_usage=None):
        self.sponsored_usage = sponsored_usage
        self.authorize = authorize
        self.serial = serial
        self.store, self.owner, self.budget, self.prices = store, owner, budget, prices
        self.reserved = amount(reservation_micros, positive=True)
        if not reservation_basis:
            raise ValueError('reservation_basis_required')
        self.reservation_basis, self.delivery = reservation_basis, delivery

    @staticmethod
    def wire_payload(request):
        messages = ([request.system_message] if request.system_message else []) + list(request.messages)
        settings = dict(request.model_settings)
        settings['tools'] = [convert_to_openai_tool(t) for t in request.tools]
        if request.tool_choice is not None:
            settings['tool_choice'] = request.tool_choice
        payload = request.model._get_request_payload(messages, **settings)
        return payload

    def prepare(self, request, *, actor, basis, profile):
        """Reserve using native execution identity; callers must preserve this context."""
        from .deepseek_structured_agents import ReasoningPreservingChatDeepSeek
        try:
            native = get_config().get('configurable', {})
        except RuntimeError as exc:
            raise DispatchBlocked('native_model_step_identity_missing') from exc
        identity = [native.get('thread_id'), native.get('checkpoint_ns', ''), native.get('__pregel_task_id'), actor]
        if not identity[0] or not identity[2] or not actor:
            raise DispatchBlocked('native_model_step_identity_missing')
        if profile.model != self.prices.model:
            raise DispatchBlocked('model_price_binding_mismatch')
        if request.response_format is not None:
            raise DispatchBlocked('structured_response_replay_not_qualified')
        gpt = isinstance(request.model, responses.ResearchResponses)
        if (gpt != (self.prices.model in choices.RATES) or
                (gpt and (not self.authorize or not self.sponsored_usage or
                          asdict(self.prices) != choices.price(self.prices.model)))):
            raise DispatchBlocked('responses_project_grant_required')
        if not gpt and not isinstance(request.model, ReasoningPreservingChatDeepSeek):
            raise DispatchBlocked('provider_transport_not_qualified')
        if request.model.max_retries != 0:
            raise DispatchBlocked('provider_automatic_retry_forbidden')
        key = sha256(json.dumps(identity).encode()).hexdigest()
        payload = self.wire_payload(request)
        if payload.get('model') != self.prices.model:
            raise DispatchBlocked('request_model_price_binding_mismatch')
        policy = {'token_budget': basis.model_dump(mode='json'), 'price': asdict(self.prices),
                  'reservation_micros': self.reserved, 'reservation_basis': self.reservation_basis,
                  'delivery': self.delivery}
        if self.serial and not self.sponsored_usage:
            policy['require_settled_budget'] = True
        reserved = self.reserved
        if gpt:
            if payload.get('max_output_tokens') != basis.max_output_tokens:
                raise DispatchBlocked('responses_output_budget_mismatch')
            from sec_agent.adapters import model_controls
            self.authorize()
            saved = self.store.lookup(self.owner, self.budget, key)
            if saved is None:
                state = model_controls.snapshot(self.store, self.owner, self.budget)
                remaining = state.scope(**self.sponsored_usage, delivery=self.delivery)
                if remaining['available_micros'] < reserved:
                    raise DispatchBlocked('responses_budget_not_available')
                inputs = request.model.count(payload)
            else:
                inputs = saved['basis']['counted_input_tokens']
            upper = inputs + 2048
            reserved = max(reserved, choices.charge(self.prices.model, upper, 0, upper, payload['max_output_tokens']))
            policy.update(safety_identifier=responses.digest(['fin-member',self.sponsored_usage['member']]),
                          counted_input_tokens=inputs, input_margin_tokens=2048,
                          reasoning_effort=payload['reasoning']['effort'], reservation_micros=reserved,
                          cache_write_rate=choices.RATES[self.prices.model][2])
        # Older sponsored calls included the serial policy in their fingerprint.
        # Reconstruct it only for an existing identity. New steps use the locked
        # pool/member/thread admission calculation including outstanding holds.
        if self.sponsored_usage:
            if not gpt:
                saved = self.store.lookup(self.owner, self.budget, key)
                # An old receipt must retain its original fingerprint. New steps
                # price the actual payload without mutating signed project grants.
                if self.prices.model in choices.DS and (
                        saved is None or saved['basis'].get('reservation_basis') == 'deepseek_wire_v1'):
                    estimate = choices.text_reservation(asdict(self.prices), payload)
                    reserved = estimate['reservation_micros']
                    policy.update(estimate)
                    if reserved > self.reserved:
                        raise DispatchBlocked('sponsored_reservation_too_small')
            if saved and saved['basis'].get('require_settled_budget'):
                policy['require_settled_budget'] = True
        fingerprint = sha256(json.dumps({'payload': payload, 'policy': policy,
                                        'provider_base': str(request.model.openai_api_base)}, sort_keys=True,
                                       ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        if self.authorize:
            self.authorize()
        # Attribution does not change the original request or its replay fingerprint.
        if self.sponsored_usage is not None:
            policy['sponsored_usage'] = self.sponsored_usage
        prior = self.store.reserve(self.owner, self.budget, key, fingerprint,
                                  reserved, policy, currency=self.prices.currency, delivery=self.delivery)
        self.last_reservation = reserved
        return {**prior, **({'wire_digest': responses.digest(payload), 'safety_identifier': policy['safety_identifier']} if gpt else {}), 'key': key, 'actor': actor, 'call_id': str(prior['call_id'])}

    def replay(self, prior, replay_sink):
        if prior['status'] == 'received':
            if prior['response'].get('dispatch_failure'):
                raise DispatchBlocked('prior_dispatch_failed_no_retry')
            replay_sink({'event': 'replay', 'status': 'saved_response', 'actor': prior['actor'],
                         'call_id': prior['call_id'], 'provider_call_attempted': False})
            return ModelResponse(result=messages_from_dict(prior['response']['messages']))

    def settle(self, prior, result):
        if result.structured_response is not None:
            raise ValueError('typed_structured_response_replay_not_qualified')
        if any(isinstance(m, AIMessage) and m.response_metadata.get('finish_reason') not in {
                'stop', 'tool_calls', 'length', 'content_filter', 'insufficient_system_resource', 'aborted'} for m in result.result):
            raise DispatchBlocked('provider_terminal_response_missing')
        self.store.received(self.owner, self.budget, prior['key'],
                            {'messages': messages_to_dict(result.result)}, self.prices.cost(result))

    def record_failure(self, prior, exc):
        from .response_stream import ResponseFailure
        if isinstance(exc, ResponseFailure) and exc.operation == 'responses' and self.prices.model in choices.RATES:
            receipt = exc.receipt or {}
            actual = self.prices.responses_cost(receipt.get('usage'), receipt.get('service_tier', 'default'))
            if actual is None and exc.rejected:
                actual = 0
            if actual is not None:
                # Persist the rejection/usage receipt, never a replayable assistant answer.
                failure = dict(code=exc.code, phase=exc.phase, status=exc.status_code,
                               response_id=receipt.get('id'), usage=receipt.get('usage'),
                               service_tier=receipt.get('service_tier'), rejected=exc.rejected)
                return self.store.received(self.owner, self.budget, prior['key'],
                                           dict(stop_required=True, dispatch_failure=failure), actual)
        self.store.unknown(self.owner, self.budget, prior['key'])

    def run_sync(self, prior, handler, *, replay_sink):
        if (saved := self.replay(prior, replay_sink)) is not None:
            return saved
        try:
            with responses.permit(prior):
                result = handler(prior['call_id'])
            self.settle(prior, result)
            return result
        except BaseException as exc:
            try:
                self.record_failure(prior, exc)
            except Exception:
                pass  # Precommitted dispatched reservation remains durable.
            raise

    async def run_async(self, prior, handler, *, replay_sink):
        if (saved := self.replay(prior, replay_sink)) is not None:
            return saved
        try:
            with responses.permit(prior):
                result = await handler(prior['call_id'])
            await asyncio.to_thread(self.settle, prior, result)
            return result
        except BaseException as exc:
            # Cancellation/process death cannot make the precommitted reservation
            # disappear. Failed reconciliation itself leaves dispatched durable.
            try:
                await asyncio.shield(asyncio.to_thread(self.record_failure, prior, exc))
            except Exception:
                pass
            raise

    async def invoke(self, request, handler, *, actor, basis, profile, replay_sink):
        prior = await asyncio.to_thread(self.prepare, request, actor=actor, basis=basis, profile=profile)
        return await self.run_async(prior, handler, replay_sink=replay_sink)
