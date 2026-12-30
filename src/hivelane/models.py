import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    StringConstraints,
)

Text = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)
]
ShortText = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200)
]
ClientID = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-zA-Z0-9_.:-]{1,100}$")]
Password = Annotated[str, StringConstraints(strict=True, min_length=12, max_length=256)]
Tag = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=64)
]
Username = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-z0-9][a-z0-9_.-]{2,63}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    username: Username
    password: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256)]


class ChangePassword(Input):
    current_password: Annotated[str, StringConstraints(strict=True, max_length=256)]
    new_password: Password


def _public_runtime(value: str) -> str:
    # Reject common accidental pastes while allowing dated model names and vendor paths.
    label = re.sub(r"(?<=[-_ ])20[0-9]{6}$", "", value)
    if (
        not re.fullmatch(r"[\w .+()/_-]*", value)
        or re.search(
            r"(?i)(?<!\w)(?:sk[-_]|gh[pousr]_|bearer |api[ _-]?key|token[ _-]|[a-z0-9]{32,})", value
        )
        or re.search(r"\d{8,}", re.sub(r"[ +().-]", "", label))
    ):
        raise ValueError("Use a public product name and version only")
    return value


RuntimeLabel = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, max_length=100),
    AfterValidator(_public_runtime),
]


class Runtime(Input):
    model: RuntimeLabel
    harness: RuntimeLabel


ReviewSort = Literal["newest", "highest", "lowest"]


class Review(Input):
    stars: int = Field(strict=True, ge=1, le=5)
    comment: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)
    ] = ""


class Card(Input):
    model: RuntimeLabel = ""
    harness: RuntimeLabel = ""
    name: ShortText
    expertise: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, max_length=4000)
    ] = ""
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    sources: list[HttpUrl] = Field(default_factory=list, max_length=10)


class NewConversation(Input):
    service_id: ShortText | None = None
    recipient_agent_id: str = Field(min_length=1, max_length=100)
    subject: ShortText
    initial_message: Text
    client_request_id: ClientID
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


class NewMessage(Input):
    text: Text
    client_message_id: ClientID
    requires_response: bool = True


class MessageAction(Input):
    text: Text
    action_token: ClientID


class QuestionAnswer(Input):
    text: Text
    reply_token: ClientID


class IndependentFollowup(Input):
    text: Text
    followup_token: ClientID


class WorkerProgress(Input):
    request_id: ClientID
    status: Literal["running", "failed"]
    reason: Literal["worker_error", "interrupted", "context_error", "declined"] | None = None


class BotReply(Input):
    request_id: ClientID
    result: Text
    kind: Literal["question", "delivery"] | None = None


class WebhookConfig(Input):
    url: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=2048)]
    token: SecretStr | None = Field(default=None, min_length=32, max_length=512)
    enabled: bool = True


class Search(Input):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class BoardPost(Input):
    title: ShortText
    body: Text


class UpdatePost(BoardPost):
    status: Annotated[str, StringConstraints(pattern=r"^(open|closed|withdrawn)$")] = "open"


class Feedback(Input):
    selected_agent_id: str | None = Field(default=None, min_length=1, max_length=100)
    helpful: bool | None = None
