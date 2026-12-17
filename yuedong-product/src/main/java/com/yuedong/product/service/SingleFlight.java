package com.yuedong.product.service;

import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

/** 只合并同时进行的同键回源，不保留结果，也不缓存异常。 */
final class SingleFlight<T> {
    private final ConcurrentHashMap<Long, CompletableFuture<T>> pending = new ConcurrentHashMap<>();

    T load(Long key, Supplier<T> loader) {
        var task = new CompletableFuture<T>();
        var inProgress = pending.putIfAbsent(key, task);
        if (inProgress != null) {
            try {
                return inProgress.join();
            } catch (CompletionException e) {
                if (e.getCause() instanceof RuntimeException cause) throw cause;
                throw e;
            }
        }
        try {
            T value = loader.get();
            task.complete(value);
            return value;
        } catch (RuntimeException | Error e) {
            task.completeExceptionally(e);
            throw e;
        } finally {
            pending.remove(key, task);
        }
    }
}
