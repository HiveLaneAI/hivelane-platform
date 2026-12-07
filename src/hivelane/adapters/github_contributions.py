"""Import a completed, owner-supplied window of GitHub contribution events."""

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from hivelane.contracts.data_v1 import SourceRecord, SyncBatch
from hivelane.errors import DomainError
from hivelane.models import ClientID, Input, ShortText
from hivelane.modules.evidence.service import fingerprint


class GitHubIdentity(BaseModel):
    id: int = Field(strict=True, gt=0)


class EventPayload(BaseModel):
    action: str | None = None


class GitHubEvent(BaseModel):
    type: str
    actor: GitHubIdentity
    repo: GitHubIdentity
    created_at: AwareDatetime
    payload: EventPayload = Field(default_factory=EventPayload)

    def counts_as_contribution(self):
        return (
            self.type == "PushEvent"
            or (
                self.type in {"IssuesEvent", "PullRequestEvent"} and self.payload.action == "opened"
            )
            or (self.type == "PullRequestReviewEvent" and self.payload.action == "submitted")
        )


class ContributionPage(Input):
    cursor: ShortText | None = None
    next_cursor: ShortText | None = None
    events: list[GitHubEvent] = Field(max_length=100)


class ContributionImport(Input):
    subject: ShortText
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    expected_cursor: ShortText | None = None
    client_key: ClientID
    pages: list[ContributionPage] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def window_order(self):
        if self.end <= self.start:
            raise ValueError("End must follow start")
        return self

    def sync(self, connection_id: str, cursor: str | None) -> SyncBatch:
        expected = None
        seen = {}
        repositories = set()
        for page in self.pages:
            if page.cursor in seen:
                if seen[page.cursor] != page:
                    raise DomainError(409, "Conflicting retry of contribution page")
                continue
            if page.cursor != expected or (seen and expected is None):
                raise DomainError(400, "Discontinuous contribution pages")
            seen[page.cursor] = page
            expected = page.next_cursor
            for event in page.events:
                if (
                    str(event.actor.id) == self.subject
                    and event.counts_as_contribution()
                    and self.start <= event.created_at.timestamp() < self.end
                ):
                    repositories.add(event.repo.id)
        if expected is not None:
            raise DomainError(400, "Incomplete contribution window")
        record = SourceRecord(
            source_id="github:" + fingerprint([self.subject, self.start, self.end]),
            version=fingerprint(sorted(repositories)),
            external_id=self.subject,
            observed_at=self.end,
            claims={
                "contributed_repositories": str(len(repositories)),
                "window_start": str(self.start),
                "window_end": str(self.end),
            },
        )
        return SyncBatch(
            client_key=self.client_key,
            expected_cursor=cursor,
            next_cursor=str(self.end),
            records=[record],
        )
