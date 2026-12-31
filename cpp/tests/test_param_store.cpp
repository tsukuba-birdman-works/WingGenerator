#include "winggen/param_store.h"

#include <cmath>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    std::string src_json = (argc >= 2) ? argv[1] : "preset/27_1.json";
    std::string dst_json = (argc >= 3) ? argv[2] : "/tmp/winggen_roundtrip_27_1.json";

    winggen::ParamStore store;
    std::string err;
    if (!store.load_json(src_json, &err)) {
        std::cerr << "LOAD FAILED: " << err << "\n";
        return 1;
    }
    std::cout << "LOADED_KEYS: " << store.key_count() << "\n";

    // Round-trip save without edits
    if (!store.save_json(dst_json, &err)) {
        std::cerr << "SAVE FAILED: " << err << "\n";
        return 1;
    }

    // Verify reload + modification
    winggen::ParamStore store2;
    if (!store2.load_json(dst_json, &err)) {
        std::cerr << "RELOAD FAILED: " << err << "\n";
        return 1;
    }
    if (store2.key_count() != store.key_count()) {
        std::cerr << "KEY COUNT MISMATCH: " << store2.key_count() << " vs " << store.key_count() << "\n";
        return 1;
    }

    auto cfg = store2.to_project_config();
    cfg.base_truss_angle = 55.0;
    store2.sync_from_project_config(cfg);
    if (std::abs(store2.get_double("base_truss_angle") - 55.0) > 1e-6) {
        std::cerr << "SYNC FAILED\n";
        return 1;
    }
    std::cout << "PARAM_STORE_TEST: PASSED (" << store2.key_count() << " keys preserved)\n";
    return 0;
}
