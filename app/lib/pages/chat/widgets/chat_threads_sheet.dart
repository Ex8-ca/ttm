import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/chat_session.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Past chats: every thread you have started, newest first. Opened from the chat header.
///
/// On the main chat it lists your main threads; inside "Ask about this conversation" it lists only the threads of that one
/// conversation. Tap to open, the bin to delete (asks first), "New chat" to start another.
Future<void> showChatThreadsSheet(BuildContext context, MessageProvider provider) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    showDragHandle: true,
    builder: (_) => _ChatThreadsSheet(provider: provider),
  );
}

class _ChatThreadsSheet extends StatefulWidget {
  const _ChatThreadsSheet({required this.provider});
  final MessageProvider provider;

  @override
  State<_ChatThreadsSheet> createState() => _ChatThreadsSheetState();
}

class _ChatThreadsSheetState extends State<_ChatThreadsSheet> {
  List<ChatSessionSummary>? _threads;
  bool _failed = false;

  String? get _conversationId => widget.provider.scopedConversationId;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _failed = false);
    final result = await widget.provider.chatSessionsApi.list(conversationId: _conversationId);
    if (!mounted) return;
    setState(() {
      if (result is ApiSuccess<List<ChatSessionSummary>>) {
        _threads = result.data.where((s) => s.hasContent).toList()..sort((a, b) => b.updatedAt.compareTo(a.updatedAt));
      } else {
        _failed = true;
      }
    });
  }

  Future<void> _delete(ChatSessionSummary s) async {
    final l10n = context.l10n;
    final yes = await showOmiConfirm(context,
        title: l10n.deleteChatQuestion, message: l10n.deleteChatMessage, confirmLabel: l10n.deleteChat, destructive: true);
    if (!yes || !mounted) return;
    final ok = await widget.provider.deleteChatSession(s.id);
    if (ok) await _load();
  }

  void _newChat() {
    if (widget.provider.startFreshChat()) Navigator.of(context).pop();
  }

  Future<void> _open(ChatSessionSummary s) async {
    final nav = Navigator.of(context);
    if (await widget.provider.openChatSession(s)) nav.pop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final theme = Theme.of(context);
    final scoped = _conversationId != null;
    final current = widget.provider.chatSessionId;
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.75),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 16),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
                child: Text(scoped ? 'Chats about this conversation' : l10n.pastChats, style: theme.textTheme.titleMedium)),
            FilledButton.icon(
              key: const Key('chat_new'),
              onPressed: widget.provider.canSwitchChat ? _newChat : null,
              icon: const Icon(Icons.add, size: 18),
              label: Text(l10n.newChat),
            ),
          ]),
          const SizedBox(height: 8),
          Flexible(child: _body(theme, current)),
        ]),
      ),
    );
  }

  Widget _body(ThemeData theme, String? current) {
    if (_failed) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Row(children: [
          const Expanded(child: Text('Could not load your chats.')),
          TextButton(onPressed: _load, child: const Text('Retry')),
        ]),
      );
    }
    final threads = _threads;
    if (threads == null) {
      return const Padding(padding: EdgeInsets.symmetric(vertical: 32), child: Center(child: CircularProgressIndicator()));
    }
    if (threads.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Text(
            _conversationId != null
                ? 'No chats about this conversation yet. Ask something and it will appear here.'
                : 'No past chats yet. Ask something and it will appear here.',
            style: theme.textTheme.bodyMedium),
      );
    }
    return ListView.separated(
      shrinkWrap: true,
      itemCount: threads.length,
      separatorBuilder: (_, __) => const Divider(height: 1),
      itemBuilder: (context, i) {
        final s = threads[i];
        final selected = s.id == current;
        return ListTile(
          contentPadding: EdgeInsets.zero,
          selected: selected,
          title: Text(s.hasTitle ? s.title : (s.preview.isNotEmpty ? s.preview : 'New chat'),
              maxLines: 1, overflow: TextOverflow.ellipsis),
          subtitle: Text(
            [
              DateFormat.MMMd().add_jm().format(s.updatedAt),
              if (s.messageCount > 0) '${s.messageCount} messages',
            ].join(' · '),
            maxLines: 1,
          ),
          trailing: IconButton(
            tooltip: context.l10n.deleteChat,
            icon: const Icon(Icons.delete_outline),
            onPressed: widget.provider.canSwitchChat ? () => _delete(s) : null,
          ),
          onTap: selected ? () => Navigator.of(context).pop() : () => _open(s),
        );
      },
    );
  }
}
