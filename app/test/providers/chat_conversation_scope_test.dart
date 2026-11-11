import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/chat_session.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/providers/message_provider.dart';

ChatSessionSummary session(String id) => ChatSessionSummary(id: id, title: 'Thread $id', updatedAt: DateTime.utc(2026));
ServerMessage message(String id) =>
    ServerMessage(id, DateTime.utc(2026), id, MessageSender.human, MessageType.text, null, false, [], [], []);

/// A tiny server: one main thread, plus a thread per conversation.
class FakeSessions extends ChatSessionsApi {
  final conversationThreadCalls = <String>[];
  final createCalls = <String?>[];
  final listCalls = <String?>[];

  @override
  Future<ApiResult<ChatSessionSummary>> conversationThread(String conversationId) async {
    conversationThreadCalls.add(conversationId);
    return ApiSuccess(session('thread-of-$conversationId'));
  }

  @override
  Future<ApiResult<ChatSessionSummary>> create({String? conversationId}) async {
    createCalls.add(conversationId);
    return ApiSuccess(session(conversationId == null ? 'new-main' : 'new-in-$conversationId'));
  }

  @override
  Future<ApiResult<List<ChatSessionSummary>>> list({int offset = 0, int limit = 50, String? conversationId}) async {
    listCalls.add(conversationId);
    return ApiSuccess([session(conversationId == null ? 'main-1' : 'thread-of-$conversationId')]);
  }

  @override
  Future<ApiResult<List<ServerMessage>>> messages(String id, {int offset = 0, int limit = 100}) async =>
      ApiSuccess([message('msg-of-$id')]);

  @override
  Future<ApiResult<String>> title(String id, List<ServerMessage> messages) async => const ApiSuccess('Title');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('a conversation chat shows only that conversation\'s thread, never the main chat', () async {
    final api = FakeSessions();
    final provider = MessageProvider(sessionsApi: api)..legacyMessagesLoader = ({appId, dropdownSelected = false}) async => [message('legacy-main')];
    addTearDown(provider.dispose);
    await provider.refreshMessages();
    expect(provider.messages.map((m) => m.id), ['legacy-main']);

    await provider.openConversationChat('conv-A');
    expect(api.conversationThreadCalls, ['conv-A']);
    expect(provider.chatSessionId, 'thread-of-conv-A');
    expect(provider.scopedConversationId, 'conv-A');
    expect(provider.messages.map((m) => m.id), ['msg-of-thread-of-conv-A'], reason: 'no leftover main-chat messages');
  });

  test('closing it puts the main chat back, whichever thread it was on', () async {
    final api = FakeSessions();
    final provider = MessageProvider(sessionsApi: api);
    addTearDown(provider.dispose);
    expect(await provider.openChatSession(session('older-main-thread')), isTrue);

    await provider.openConversationChat('conv-A');
    expect(provider.chatSessionId, 'thread-of-conv-A');
    await provider.leaveConversationChat();

    expect(provider.scopedConversationId, isNull);
    expect(provider.chatSessionId, 'older-main-thread', reason: 'returns to the thread the user had open');
    expect(provider.messages.map((m) => m.id), ['msg-of-older-main-thread']);
  });

  test('closing it returns to the current main chat when no thread was open, and to a fresh chat if that was the state', () async {
    final api = FakeSessions();
    final provider = MessageProvider(sessionsApi: api)..legacyMessagesLoader = ({appId, dropdownSelected = false}) async => [message('legacy-main')];
    addTearDown(provider.dispose);
    await provider.openConversationChat('conv-A');
    await provider.leaveConversationChat();
    expect(provider.chatSessionId, isNull);
    expect(provider.messages.map((m) => m.id), ['legacy-main']);

    expect(provider.startFreshChat(), isTrue);
    await provider.openConversationChat('conv-B');
    await provider.leaveConversationChat();
    expect(provider.isFreshChat, isTrue, reason: 'a fresh (empty) main chat stays fresh');
    expect(provider.messages, isEmpty);
  });

  test('New chat inside a conversation creates a thread tied to that conversation; on the main chat it does not', () async {
    final api = FakeSessions();
    final provider = MessageProvider(sessionsApi: api)..legacyMessagesLoader = ({appId, dropdownSelected = false}) async => [message('legacy-main')];
    addTearDown(provider.dispose);

    await provider.openConversationChat('conv-A');
    expect(provider.startFreshChat(), isTrue);
    await provider.prepareChatSession();
    expect(api.createCalls, ['conv-A']);
    expect(provider.chatSessionId, 'new-in-conv-A');

    await provider.leaveConversationChat();
    expect(provider.startFreshChat(), isTrue);
    await provider.prepareChatSession();
    expect(api.createCalls, ['conv-A', null], reason: 'back on the main chat, new threads are main threads');
  });
}
