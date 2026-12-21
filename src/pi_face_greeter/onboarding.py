"""`pgf setup`: the first-run questions, asked on the Pi itself, for the secrets that gate the rest.

Everything else (the owner, the office, the calendar) is set up on the admin page, which the PIN
chosen here protects. Anything skipped can be added there later.
"""

from collections.abc import Callable

from pi_face_greeter.keys import (
    ANTHROPIC_KEY,
    CLAUDE_KEYS_URL,
    PIN_KEY,
    EnvFile,
    KeyProblem,
    check_claude_key,
    check_pin,
    random_pin,
)

Ask = Callable[[str], str]
Say = Callable[[str], None]


def confirm(ask: Ask, question: str) -> bool:
    return ask(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def choose_pin(env: EnvFile, ask: Ask, ask_secret: Ask, say: Say) -> None:
    if env.get(PIN_KEY) and not confirm(ask, "The admin PIN is already set. Change it?"):
        return
    say("The admin PIN protects the admin page, where you manage people, keys, and settings.")
    while True:
        pin = ask_secret("Choose a PIN of 6 to 12 digits, or press Enter for a random one: ")
        if not pin.strip():
            pin = random_pin()
            say(f"Your admin PIN is {pin}. Write it down now; it won't be shown again.")
            break
        try:
            pin = check_pin(pin)
        except KeyProblem as problem:
            say(str(problem))
            continue
        if ask_secret("Type it again: ").strip() == pin:
            break
        say("Those didn't match. Try again.")
    env.set(PIN_KEY, pin)
    say("Admin PIN saved.")


def add_claude_key(
    env: EnvFile, ask: Ask, ask_secret: Ask, say: Say, check: Callable[[str], str]
) -> None:
    if env.get(ANTHROPIC_KEY):
        say(f"A Claude API key is set (ending in {env.last_four(ANTHROPIC_KEY)}).")
        if not confirm(ask, "Replace it?"):
            return
    say(f"Freyja talks using Claude. Create an API key at {CLAUDE_KEYS_URL}")
    while True:
        key = ask_secret("Paste the key (it stays hidden), or press Enter to skip: ").strip()
        if not key:
            say("Skipped. Add it later on the admin page under Settings.")
            return
        try:
            env.set(ANTHROPIC_KEY, check(key))
        except KeyProblem as problem:
            say(str(problem))
            continue
        say("The key works. Saved.")
        return


def run(
    env: EnvFile,
    ask: Ask,
    ask_secret: Ask,
    say: Say,
    admin_url: str,
    check: Callable[[str], str] = check_claude_key,
) -> None:
    say("Setting up Freyja. Secrets are saved only on this Pi, in .env.\n")
    choose_pin(env, ask, ask_secret, say)
    say("")
    add_claude_key(env, ask, ask_secret, say, check)
    say(
        f"\nNext, open the admin page at {admin_url} and log in with your PIN. Its checklist "
        "walks you through the rest: who the owner is, the office address, and the calendar."
    )
