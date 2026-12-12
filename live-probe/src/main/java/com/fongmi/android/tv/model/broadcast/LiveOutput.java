package com.fongmi.android.tv.model.broadcast;

import java.io.IOException;
import java.util.*;
import static com.fongmi.android.tv.model.broadcast.RoomProvider.*;

/** Shared output boundary for native adapters and declarative rules. */
final class LiveOutput {
    private LiveOutput() {}
    static List<Category> categories(List<Category> values) throws IOException {
        if (values == null || values.size() > 5000) throw new IOException("INVALID_CATEGORIES");
        Map<String,Category> unique = new LinkedHashMap<>();
        for (Category value : values) {
            if (value == null || value.id() == null || value.name() == null || value.name().isBlank())
                throw new IOException("INVALID_CATEGORY");
            unique.putIfAbsent(value.id(), value);
        }
        return List.copyOf(unique.values());
    }
    static Page page(String platform, Page value) throws IOException {
        if (value == null || value.rooms() == null || value.rooms().size() > 5000)
            throw new IOException("INVALID_ROOM_PAGE");
        Map<String,Room> unique = new LinkedHashMap<>();
        for (Room room : value.rooms()) {
            if (room == null || !platform.equals(room.provider()) || room.id() == null
                    || room.id().isBlank() || room.id().length() > 256 || room.id().matches(".*[/\\s$?#].*"))
                throw new IOException("INVALID_ROOM_IDENTITY");
            String title = room.title() == null ? "" : room.title().trim();
            if (title.isEmpty()) title = room.owner() == null ? "" : room.owner().trim();
            if (title.isEmpty()) title = room.id();
            unique.putIfAbsent(room.id(), new Room(platform, room.id(), title,
                    room.cover() == null ? "" : room.cover(), room.owner() == null ? "" : room.owner(), room.adult(),
                    room.status() == null ? "unknown" : room.status()));
        }
        return new Page(List.copyOf(unique.values()), value.more());
    }
    static Play play(Play value) throws IOException {
        if (value == null || value.streams().isEmpty() || value.streams().size() > 100)
            throw new IOException("NO_PLAYABLE_STREAM");
        for (Stream stream : value.streams()) {
            okhttp3.HttpUrl url = okhttp3.HttpUrl.parse(stream.url());
            if (url == null || !Set.of("http", "https").contains(url.scheme()))
                throw new IOException("INVALID_MEDIA_URL");
        }
        return value;
    }
}
