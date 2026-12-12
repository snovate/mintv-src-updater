package com.fongmi.android.tv.model.broadcast;

import java.util.*;

/** Java protocol boundary. No VOD Site, Spider, source health or catalog participates. */
public interface RoomProvider {
    record Category(String id, String name, String parent) {
        public Category(String id, String name) { this(id, name, ""); }
    }
    record Room(String provider, String id, String title, String cover, String owner, boolean adult, String status) {
        public Room(String provider, String id, String title, String cover, String owner, boolean adult) {
            this(provider, id, title, cover, owner, adult, "unknown");
        }
        public Room(String provider, String id, String title, String cover, String owner) {
            this(provider, id, title, cover, owner, false);
        }
    }
    record Page(List<Room> rooms, boolean more) {}
    record Stream(String url, String name, Map<String, String> headers, String type, long expiresAt) {
        public Stream(String url, String name) { this(url, name, Map.of(), "", 0); }
        public Stream {
            headers = Map.copyOf(headers);
        }
    }
    record Play(List<Stream> streams, Map<String, String> headers) {
        public Play {
            streams = List.copyOf(streams);
            headers = Map.copyOf(headers);
        }
    }
    String id();
    default String name() { return id(); }
    enum Availability { DIRECTORY, ROOM_ONLY, RETIRED }
    default Availability availability() { return Availability.DIRECTORY; }
    default String limitation() { return ""; }
    List<Category> categories() throws Exception;
    Page rooms(String category, int page) throws Exception;
    Play play(String room) throws Exception;
}
