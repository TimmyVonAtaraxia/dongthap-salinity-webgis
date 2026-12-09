"""Source licence overrides and owner-approved read-only water display.

The 05/12 owner decision opens displayed scalar readings and daily model values.
Keep source licence metadata separate; raw downloads and deferred sources stay closed.
"""

# observation datasets of the research snapshot that its builder marked INTERNAL but whose licence allows publication
DATASET_OVERRIDES = {
    'odm_salinity_20261129': 'CC BY-SA, Open Development Mekong (tổng hợp từ NCHMF; phiên bản giấy phép không nêu)',
}
# time series of the snapshot, same rule
SERIES_OVERRIDES = {
    'fes_ham_luong': 'Dẫn xuất từ FES2022b (AVISO License: được chia sẻ sản phẩm dẫn xuất, ghi nguồn CNES/AVISO)',
    'q_tanchau': 'CC BY-NC-SA 4.0 (bộ dữ liệu Hull; phi thương mại, chia sẻ tương tự)',
    'q_mythuan': 'CC BY-NC-SA 4.0 (bộ dữ liệu Hull; phi thương mại, chia sẻ tương tự)',
}

# Owner instruction 05/12/2026: anonymous visitors can read water measurements and
# their displayed forecasts/interpolation. This is an application publication decision,
# not a change to the recorded source licence. Raw files and deferred sources remain closed.
PUBLIC_WATER_READINGS = True
PUBLIC_DAILY_MODEL_VALUES = True
PUBLIC_READING_DATASETS = frozenset({
    'tiengiang_dry_bulletins_20261129', 'tiengiang_dry_notices_20261129',
    'tiengiang_live_2026_27',
    'mrc_raw', 'mrc_inventory_20261129', 'nchmf_salinity_20261129', 'new_data_search_20261029',
})


def observation_is_public(row):
    return row.get('rights_class') == 'PUBLIC' or (
        PUBLIC_WATER_READINGS and row.get('source_dataset') in PUBLIC_READING_DATASETS)
