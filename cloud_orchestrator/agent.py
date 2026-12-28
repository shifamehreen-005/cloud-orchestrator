from google.adk.agents import Agent

from cloud_orchestrator.models import resolve_model

root_agent = Agent(
    model=resolve_model(),
    name='root_agent',
    description='A helpful assistant for user questions.',
    instruction='Answer user questions to the best of your knowledge',
)
