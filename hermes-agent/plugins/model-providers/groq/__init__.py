from providers import register_provider
from providers.base import ProviderProfile

groq = ProviderProfile(
    name="groq",
    aliases=("groq-cloud",),
    env_vars=("GROQ_API_KEY",),
    display_name="Groq",
    description="Groq — ultra-fast inference on custom LPU hardware",
    signup_url="https://console.groq.com/keys",
    base_url="https://api.groq.com/openai/v1",
    fallback_models=(
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "openai/gpt-oss-120b",
    ),
    default_aux_model="llama-3.1-8b-instant",
)

register_provider(groq)
