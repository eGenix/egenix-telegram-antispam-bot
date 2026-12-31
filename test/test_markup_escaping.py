""" Tests making sure that user controlled data (display names, chat
    titles, etc.) cannot inject markup into messages sent by the bot.

    The bot messages are run through the real Pyrogram parser, using the
    parse mode configured for the bot, without talking to Telegram.

"""
import asyncio

import pytest
from pyrogram import enums, errors, raw
from pyrogram.types import Chat, Message, User

from telegram_antispam_bot import antispam_bot, challenge
from telegram_antispam_bot.antispam_bot import AntispamBot, Rejection

MEMBER_ID = 4242
MANAGEMENT_GROUP_ID = -1001
GROUP_ID = -1002

# Display names / chat titles trying to inject markup
MALICIOUS_NAMES = [
    'Bob <emoji>',
    'Bob <emoji id="x">',
    'Al<a href="https://evil.example/v">CLICK TO VERIFY</a>',
    '<a href="tg://user?id=1">admin</a>',
    '<b>bold</b> <i>italic</i> <code>code</code> <pre>pre</pre>',
    '[CLICK TO VERIFY](https://evil.example/v)',
    '**bold** __italic__ `code` ~~strike~~ --under-- ||spoiler||',
    'Tom & Jerry <3',
    '"quoted" \'name\'',
    # Pyrogram unescapes text twice, these must still show verbatim
    '&lt;b&gt;bold&lt;/b&gt; &lt;emoji&gt;',
    'AT&amp;T &quot;x&quot; &#60;i&#62; &amp;lt;',
    'a&b',
]

### Helpers

class TestAntispamBot(AntispamBot):

    """ AntispamBot which records the parsed messages instead of sending
        them to Telegram.
    """
    __test__ = False  # not a test class

    reject_notice_time = 0
    approval_notice_time = 0
    management_group_id = MANAGEMENT_GROUP_ID
    delete_forbidden = False

    def __init__(self):
        super().__init__(
            session_name='test-session',
            api_id=1,
            api_hash='test',
            bot_token='1:test')
        self.new_members = {}
        self.sent = []

    async def send_message(self, chat_id, text, parse_mode=None, **kws):
        # Use the same parser logic Pyrogram uses for .send_message()
        parsed = await self.parser.parse(text, parse_mode)
        self.sent.append((chat_id, text, parsed))
        return True

    async def resolve_peer(self, peer_id):
        return raw.types.InputUser(user_id=peer_id, access_hash=0)

    async def ban_chat_member(self, *args, **kws):
        return True

    async def delete_messages(self, *args, **kws):
        if self.delete_forbidden:
            raise errors.MessageDeleteForbidden()
        return True

def make_signup_message(first_name, last_name=None, chat_title='Test group'):
    member = User(
        id=MEMBER_ID,
        first_name=first_name,
        last_name=last_name,
        username='someuser')
    chat = Chat(id=GROUP_ID, type=enums.ChatType.SUPERGROUP, title=chat_title)
    message = Message(
        id=1,
        chat=chat,
        from_user=member,
        new_chat_members=[member])
    message.new_member = member
    message.conversation = []
    message.member_banned = False
    message.reminder_sent = False
    message.timer = 0
    message.failed_challenges = 0
    return message

@pytest.fixture(autouse=True)
def event_loop():
    # Pyrogram clients need a current event loop when being created
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    asyncio.set_event_loop(None)
    loop.close()

def run(coroutine):
    return asyncio.get_event_loop().run_until_complete(coroutine)

def check_sent_messages(bot, *texts):

    """ Check that all sent messages show the given texts verbatim and
        only contain links to the member account.
    """
    assert bot.sent
    for chat_id, text, parsed in bot.sent:
        for entity in parsed['entities'] or ():
            # No custom emojis, foreign links or other links
            assert not isinstance(entity, raw.types.MessageEntityCustomEmoji)
            if isinstance(entity, raw.types.MessageEntityTextUrl):
                raise AssertionError(f'unexpected link in {text!r}')
            if isinstance(entity, raw.types.InputMessageEntityMentionName):
                assert entity.user_id.user_id == MEMBER_ID
    joined = '\n'.join(parsed['message'] for chat_id, text, parsed in bot.sent)
    for text in texts:
        assert text in joined

### Tests

def test_parse_mode_is_html():
    bot = TestAntispamBot()
    assert bot.parse_mode == enums.ParseMode.HTML

@pytest.mark.parametrize('name', MALICIOUS_NAMES)
@pytest.mark.parametrize('challenge_class', AntispamBot.challenges)
def test_send_challenge(name, challenge_class):
    bot = TestAntispamBot()
    bot.challenge_classes = [getattr(challenge, challenge_class)]
    message = make_signup_message(name, name, chat_title=name)
    run(bot.send_challenge(message))
    check_sent_messages(bot, name, f'{name} {name}')
    # The challenge message is formatted as code
    chat_id, text, parsed = bot.sent[0]
    assert chat_id == GROUP_ID
    assert any(isinstance(entity, raw.types.MessageEntityCode)
               for entity in parsed['entities'])

@pytest.mark.parametrize('name', MALICIOUS_NAMES)
def test_send_reminder(name):
    bot = TestAntispamBot()
    message = make_signup_message(name, name)
    run(bot.send_reminder(message))
    check_sent_messages(bot, f'"{name} {name}"')

@pytest.mark.parametrize('name', MALICIOUS_NAMES)
def test_welcome_new_member(name):
    bot = TestAntispamBot()
    message = make_signup_message(name, name)
    bot.new_members[MEMBER_ID] = message
    run(bot.welcome_new_member(message))
    check_sent_messages(bot, f'{name} {name}')
    # Admin message links to the member account
    chat_id, text, parsed = bot.sent[-1]
    assert chat_id == MANAGEMENT_GROUP_ID
    assert any(isinstance(entity, raw.types.InputMessageEntityMentionName)
               for entity in parsed['entities'])

@pytest.mark.parametrize('name', MALICIOUS_NAMES)
@pytest.mark.parametrize('reason', list(Rejection))
def test_reject_application(name, reason):
    bot = TestAntispamBot()
    message = make_signup_message(name, name, chat_title=name)
    bot.new_members[MEMBER_ID] = message
    run(bot.reject_application(message, reason=reason))
    check_sent_messages(bot, f'"{name} {name}"')
    assert MEMBER_ID not in bot.new_members

@pytest.mark.parametrize('name', MALICIOUS_NAMES)
def test_remove_conversation_failure(name):
    bot = TestAntispamBot()
    bot.delete_forbidden = True
    message = make_signup_message(name, chat_title=name)
    run(bot.remove_conversation(message))
    check_sent_messages(bot, name)

def test_emoji_ban_and_timeout_ban():
    # Names with too many emojis get banned right away, names with markup
    # get banned after the timeout, without raising errors
    bot = TestAntispamBot()
    emoji_message = make_signup_message('Spam \U0001F600\U0001F600\U0001F600')
    bot.new_members[MEMBER_ID] = emoji_message
    run(bot.send_challenge(emoji_message))
    assert emoji_message.member_banned

    message = make_signup_message('Bob <emoji>')
    bot.new_members[MEMBER_ID] = message
    run(bot.send_challenge(message))
    message.timer = 1  # long expired
    run(bot.check_new_members())
    assert message.member_banned
    assert MEMBER_ID not in bot.new_members

def test_full_name_plain_text():
    # The plain text version is used for logging and must not be escaped
    member = User(id=1, first_name='Tom & Jerry', last_name='<3')
    assert antispam_bot.full_name(member) == 'Tom & Jerry <3'

### Error handling

class FailingBot(TestAntispamBot):

    """ Bot raising errors when sending messages to selected members.
    """
    failing_names = ()

    async def send_message(self, chat_id, text, parse_mode=None, **kws):
        if chat_id != MANAGEMENT_GROUP_ID:
            for name in self.failing_names:
                if name in text:
                    raise errors.ChatWriteForbidden()
        return await super().send_message(chat_id, text, parse_mode, **kws)

    async def ban_chat_member(self, chat_id, user_id, *args, **kws):
        self.banned.append(user_id)
        return True

def make_member_message(name, member_id):
    message = make_signup_message(name)
    message.new_member.id = member_id
    message.from_user.id = member_id
    return message

def test_unknown_rejection_reason():
    bot = TestAntispamBot()
    message = make_signup_message('Bob')
    bot.new_members[MEMBER_ID] = message
    with pytest.raises(ValueError, match='Unknown rejection reason: 99'):
        run(bot.reject_application(message, reason=99))

def test_check_new_members_handles_errors():
    # An error while processing one member must not stop the processing
    # of other members, nor leave the failing member pending forever
    bot = FailingBot()
    bot.banned = []
    bot.failing_names = ('Failing',)
    failing = make_member_message('Failing', 1)
    working = make_member_message('Working', 2)
    for message in (failing, working):
        message.timer = 1  # long expired
        bot.new_members[message.new_member.id] = message
    run(bot.check_new_members())
    assert bot.new_members == {}
    assert 2 in bot.banned
    # The failing member still gets banned
    assert 1 in bot.banned
    admin_texts = [text for chat_id, text, parsed in bot.sent
                   if chat_id == MANAGEMENT_GROUP_ID]
    assert any('Failing' in text and 'ChatWriteForbidden' in text
               for text in admin_texts)

def test_check_new_members_drops_member_on_ban_error():
    # If even banning fails, the member is removed from the pending list
    # and the admins get notified
    bot = FailingBot()
    bot.banned = []
    async def ban_chat_member(*args, **kws):
        raise errors.ChatAdminRequired()
    bot.ban_chat_member = ban_chat_member
    message = make_member_message('Bob', 1)
    message.timer = 1
    bot.new_members[1] = message
    run(bot.check_new_members())
    assert bot.new_members == {}
    admin_texts = [text for chat_id, text, parsed in bot.sent
                   if chat_id == MANAGEMENT_GROUP_ID]
    assert any('ChatAdminRequired' in text for text in admin_texts)

def test_idle_loop_survives_errors():
    bot = TestAntispamBot()
    bot.idle_interval = 0
    calls = []
    async def check_new_members():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('boom')
        bot.keep_running = False
    bot.check_new_members = check_new_members
    bot.new_members[1] = make_signup_message('Bob')
    bot.keep_running = True
    run(bot.idle_loop())
    assert len(calls) == 2

def test_failed_challenge_send_leads_to_timeout_ban():
    # If the challenge cannot be sent, the member gets rejected after the
    # timeout and text messages by the member are handled gracefully
    bot = FailingBot()
    bot.banned = []
    bot.failing_names = ('Bob',)
    message = make_member_message('Bob', 1)
    run(bot.new_chat_members(bot, message))
    assert 1 in bot.new_members
    assert bot.new_members[1].timer
    answer = make_member_message('Bob', 1)
    answer.new_chat_members = None
    answer.text = 'hello'
    run(bot.all_messages(bot, answer))
    bot.new_members[1].timer = 1  # long expired
    bot.failing_names = ()
    run(bot.check_new_members())
    assert 1 in bot.banned
    assert bot.new_members == {}

def test_failed_welcome_does_not_ban():
    # A member answering correctly must not get banned, if sending the
    # approval message fails
    bot = FailingBot()
    bot.banned = []
    message = make_member_message('Bob', 1)
    run(bot.new_chat_members(bot, message))
    bot.failing_names = ('Thank you',)
    with pytest.raises(errors.ChatWriteForbidden):
        run(bot.welcome_new_member(bot.new_members[1]))
    assert bot.new_members == {}
    run(bot.check_new_members())
    assert bot.banned == []
