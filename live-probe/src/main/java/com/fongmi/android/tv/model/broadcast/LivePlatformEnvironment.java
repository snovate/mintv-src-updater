package com.fongmi.android.tv.model.broadcast;
import com.google.gson.JsonObject;
/** Server boundaries: no Android preferences, private address rewrites or adult unlock. */
final class LivePlatformEnvironment {
    static JsonObject categoryCache(String id) { return null; }
    static void saveCategories(String id, JsonObject value) {}
    static String address(String url) { return url; }
    static boolean adultUnlocked() { return false; }
}
