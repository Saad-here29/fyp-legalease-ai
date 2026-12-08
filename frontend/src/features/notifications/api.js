// Notifications API calls: list, unread count, and mark one or all as read.
import client from "@/api/client";
import { ENDPOINTS } from "@/api/endpoints";

export const notificationsApi = {
  list: (params = {}) => client.get(ENDPOINTS.notifications.list, { params }).then((r) => r.data),
  unreadCount: () => client.get(ENDPOINTS.notifications.unreadCount).then((r) => r.data),
  markRead: (id) => client.post(ENDPOINTS.notifications.read(id)).then((r) => r.data),
  markAllRead: () => client.post(ENDPOINTS.notifications.readAll).then((r) => r.data),
};
