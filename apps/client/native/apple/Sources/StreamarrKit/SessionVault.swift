#if canImport(Security)
    import Foundation
    import Security

    /// One non-synchronizing device session. The caller must match the configured
    /// origin before using it, even after changing servers while the app was closed.
    public struct SessionVault {
        private let item: [String: Any]
        public struct Failure: Error { public let status: OSStatus }

        public init() {
            item = [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: (Bundle.main.bundleIdentifier ?? "dev.luebke.streamarr")
                    + ".session",
                kSecAttrAccount as String: "active",
                kSecAttrSynchronizable as String: false,
            ]
        }

        public func read() throws -> Data? {
            var query = item
            query[kSecReturnData as String] = true
            query[kSecMatchLimit as String] = kSecMatchLimitOne
            var result: CFTypeRef?
            let status = SecItemCopyMatching(query as CFDictionary, &result)
            if status == errSecItemNotFound { return nil }
            guard status == errSecSuccess else { throw Failure(status: status) }
            return result as? Data
        }

        public func save(_ data: Data) throws {
            let changes: [String: Any] = [
                kSecValueData as String: data,
                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            ]
            let status = SecItemUpdate(item as CFDictionary, changes as CFDictionary)
            if status == errSecItemNotFound {
                let inserted = SecItemAdd(item.merging(changes) { _, value in value } as CFDictionary, nil)
                guard inserted == errSecSuccess else { throw Failure(status: inserted) }
            } else if status != errSecSuccess {
                throw Failure(status: status)
            }
        }

        public func clear() throws {
            let status = SecItemDelete(item as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure(status: status) }
        }
    }
#endif
