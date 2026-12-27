"""The JSON the model must return.

Every field is required and uses null for "not said". The model can silently drop
an optional field that comes before a required one, so there are no optional fields.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CustomerReply(BaseModel):
    """What one customer reply means."""

    model_config = ConfigDict(extra="forbid")

    danger: bool = Field(
        description="True if the customer reports a danger from the appliance now: burning smell, "
        "smoke, sparks, fire, electric shock or gas leak."
    )
    do_not_call: bool = Field(
        description="True if the customer asks not to be called again, or to stop calling them. "
        "'Call me later' or 'do not call before 10' is false."
    )
    intent: Literal["confirm", "cancel", "reschedule", "unavailable", "details", "question", "unclear"] = Field(
        description="confirm: wants the visit as it is. cancel: does not want the visit. "
        "reschedule: wants another time. unavailable: says they will not be home. "
        "details: answers the question that was asked. question: only asks something. "
        "unclear: none of these."
    )
    question: str | None = Field(
        description="The customer's question about price, payment, warranty or service, copied in the language "
        "they used, not translated. "
        "Null if they did not ask one."
    )
    appliance_problem: str | None = Field(
        description="What is wrong with the appliance, in short English. Null if not said in this reply."
    )
    address_landmark: str | None = Field(
        description="A place near the home, in short English, with its direction word (near, behind, opposite). "
        "Null if not said in this reply."
    )
    preferred_slot: Literal["09-11", "11-13", "14-16", "16-18"] | None = Field(
        description="The visit slot the customer wants, or the closest one if they are vague. "
        "Null if they gave no time."
    )
    slot_certainty: Literal["exact", "vague", "otherday", "none"] = Field(
        description="exact: names the hours of one slot, names one clock time, or says yes to the slot asked about. "
        "vague: hesitant (maybe, sometime), or only a part of the day such as evening. "
        "otherday: wants a day other than tomorrow. none: no time given."
    )

    @field_validator("intent", "slot_certainty", mode="before")
    @classmethod
    def _lowercase(cls, value):
        # The model may change the capital letters of an enum value.
        return value.lower() if isinstance(value, str) else value


class FaqMatch(BaseModel):
    """Which FAQ entry answers the customer's question. The agent then speaks the stored answer."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str | None = Field(
        description="The id of the entry that directly answers the exact question. Null if none does."
    )
