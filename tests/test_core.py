import unittest
import yaml

from bot.line import Line, UserInfo
from bot.connection import Server, Channel, Connection
from bot.core import Bot

class TestIrcLineParsing(unittest.TestCase):
    
    def test_normal_privmsg(self):
        l = Line('dummy conn', ':Twitch!twitch@hostname.com PRIVMSG #channel :Test response')
        l.parse_line('!')
        
        self.assertEqual(l.user.nick, 'Twitch')
        self.assertEqual(l.user.user, 'twitch')
        self.assertEqual(l.user.host, 'hostname.com')
        
        self.assertEqual(l.type, 'PRIVMSG')
        self.assertEqual(l.args, ['#channel'])
        self.assertEqual(l.command, None)
        self.assertEqual(l.text, 'Test response')
        
    def test_ping(self):
        l = Line('dummy conn', 'PING :irc.example.com')
        l.parse_line('!')
        
        self.assertEqual(l.type, 'PING')
        self.assertEqual(l.args, [])
        self.assertEqual(l.command, None)
        self.assertEqual(l.text, 'irc.example.com')
        
    def test_command_privmsg(self):
        l = Line('dummy conn', ':Twitch!twitch@hostname.com PRIVMSG #channel :!echo hello church')
        l.parse_line('!')
        
        self.assertEqual(l.user.nick, 'Twitch')
        self.assertEqual(l.user.user, 'twitch')
        self.assertEqual(l.user.host, 'hostname.com')
        
        self.assertEqual(l.type, 'PRIVMSG')
        self.assertEqual(l.args, ['#channel'])
        self.assertEqual(l.command, 'echo')
        self.assertEqual(l.text, 'hello church')
        
    def test_mode(self):
        l = Line('dummy conn', ':caboose MODE caboose :+iwxz')
        l.parse_line('!')
        
        self.assertEqual(l.type, 'MODE')
        
    def test_invite(self):
        l = Line('dummy conn', ':friend!friend@example.com INVITE caboose :#caboose')
        l.parse_line('!')
        
        self.assertEqual(l.type, 'INVITE')
        self.assertEqual(l.user.nick, 'friend')
        self.assertEqual(l.text, '#caboose')
        
    def test_connection_invite_autojoin(self):
        from bot.line import Line
        settings = dict(host='irc.example.com', port=6667, pwd=None, ssl=False,
                        nickserv=False, admins=[], channels=[], ignore=[],
                        invite_autojoin=True)
        conn = Connection('test', settings)
        joined = []
        conn.join = lambda chan: joined.append(chan)
        
        l = Line(conn, ':friend!friend@example.com INVITE caboose :#caboose')
        l.parse_line('!')
        conn.invite(l)
        
        self.assertEqual(joined, ['#caboose'])
        self.assertIn('#caboose', conn.SERVER.CHANNELS)
        
        # With autojoin disabled, we should not join
        conn2 = Connection('test2', dict(settings, invite_autojoin=False))
        joined2 = []
        conn2.join = lambda chan: joined2.append(chan)
        l2 = Line(conn2, ':friend!friend@example.com INVITE caboose :#caboose')
        l2.parse_line('!')
        conn2.invite(l2)
        
        self.assertEqual(joined2, [])
        
    def test_server_toggle_invite_autojoin(self):
        server = Server('test', host='irc.example.com', port=6667, pwd=None,
                        ssl=False, nickserv=False, admins=[], channels=[],
                        ignore=[])
        self.assertEqual(server.INVITE_AUTOJOIN, False)
        
        self.assertEqual(server.toggle_invite_autojoin(), True)
        self.assertEqual(server.INVITE_AUTOJOIN, True)
        self.assertEqual(server.toggle_invite_autojoin(), False)
        self.assertEqual(server.INVITE_AUTOJOIN, False)
        
class TestReadingConfig(unittest.TestCase):
    def test_reading_correct_yaml(self):
        f = """
settings:
    nick: caboose
    leader: "!"
servers:
    test1:
        host: irc.testserver1.org
        port: 42697
        pwd: testpass
        ssl: true
        nickserv: true
        admins:
          - twitch
        channels:
          - "#caboose"
        ignore: []
    test2:
        host: irc.testserver2.org
        port: 6667
        pwd: ~
        ssl: false
        nickserv: true
        admins:
          - notlikethesoup
        channels:
          - "#caboose"
        ignore: []
          """
        cfg = yaml.load(f, Loader=yaml.SafeLoader)
        connections = {}
        
        nick = cfg['settings']['nick']
        leader = cfg['settings']['leader']
        
        for name, settings in cfg['servers'].items():
            connections[name] = Connection(name, settings)
            
        self.assertEqual(nick, 'caboose')
        self.assertEqual(leader, '!')
        
        self.assertEqual(connections['test1'].SERVER.NAME, 'test1')
        self.assertEqual(connections['test1'].SERVER.HOST, 'irc.testserver1.org')
        self.assertEqual(connections['test1'].SERVER.PORT, 42697)
        self.assertEqual(connections['test1'].SERVER.PASS, 'testpass')
        self.assertEqual(connections['test1'].SERVER.SSL, True)
        self.assertEqual(connections['test1'].SERVER.ADMINS, ['twitch'])
        
        self.assertEqual(connections['test2'].SERVER.NAME, 'test2')
        self.assertEqual(connections['test2'].SERVER.HOST, 'irc.testserver2.org')
        self.assertEqual(connections['test2'].SERVER.PORT, 6667)
        self.assertEqual(connections['test2'].SERVER.PASS, None)
        self.assertEqual(connections['test2'].SERVER.SSL, False)
        self.assertEqual(connections['test2'].SERVER.ADMINS, ['notlikethesoup'])
        
        
class TestBotInitialization(unittest.TestCase):
    
    def test_init(self):
        caboose = Bot()
        
        print(caboose.COMMANDS)
        
        
if __name__ == '__main__':
    unittest.main()