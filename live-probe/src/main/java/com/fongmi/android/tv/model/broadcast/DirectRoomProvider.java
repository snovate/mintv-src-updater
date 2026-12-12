package com.fongmi.android.tv.model.broadcast;

import java.util.List;

/** Platforms whose Pure reference intentionally exposes no anonymous directory. */
abstract class DirectRoomProvider extends PureSupport {
    @Override public Availability availability() { return Availability.ROOM_ONLY; }
    @Override public String limitation() { return "NO_PUBLIC_DIRECTORY"; }
    @Override protected List<Category> fetchCategories() { return List.of(); }
    @Override public Page rooms(String category, int page) throws Exception {
        page(page);
        throw new java.io.IOException(id().toUpperCase(java.util.Locale.ROOT) + "_NO_PUBLIC_DIRECTORY");
    }
}
