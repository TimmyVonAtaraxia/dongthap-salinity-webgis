"""Entity definitions for the 14 coordinate-conflict name groups (+ Chợ Lách, mis-slugged in round 4-5).

Members are referenced by STABLE candidate_id ('v5:<location_id>', 'zen23497554:<station>', 'gfz:SON_DOC',
'nmt:<doc_code>'), never by list position. `link`:
  AUTO        - identity relation derived from distance/branch/chainage heuristics (never DIFFERENT_ENTITIES)
  <relation>  - explicit relation with a written reason
REJECTED coordinates (v5 coordinate_quality=REJECTED) are listed so provenance is kept, but they get role REJECTED,
no identity relation, and can never create an entity or an anchor.
"""

ENTITIES = [
    dict(
        entity_id='MYTHO', vn_name='Mỹ Tho', kind='station', branch='Sông Tiền', branch_note='nhánh Mỹ Tho theo GRIT',
        rep='v5:LV3_MY_THO__MRC',
        rep_reason='Chủ dự án đã duyệt MRC_019805 (OWNER_APPROVED) trong v5; giữ nguyên, không duyệt lại.',
        members={
            'v5:LV3_MY_THO__ZEN': dict(link='UNRESOLVED_IDENTITY', reason=(
                'ODM_MY_THO: v5 quyết định giữ chuỗi ODM tách khỏi MRC, không áp tọa độ MRC cho ODM. Mới chỉ biết '
                'đây là chuỗi dữ liệu khác, chưa chứng minh là trạm vật lý độc lập (cách MRC 3,1 km): quan hệ '
                'thực thể chưa xác minh, KHÔNG tính neo độc lập.')),
            'v5:LV3_MY_THO__MRC2018': dict(link='REJECTED'),
        },
        series=[], note='Giữ quyết định v5; MRC_VN_019805 (mrc2018) bị REJECTED, không tạo thực thể.'),
    dict(
        entity_id='TANCHAU', vn_name='Tân Châu', kind='station', branch='Sông Tiền', branch_note='thượng lưu (Tân Châu)',
        rep='v5:LV3_TAN_CHAU__MRC', rep_reason='OWNER_APPROVED trong v5.',
        members={'v5:LV3_TAN_CHAU__MRC2018': dict(link='REJECTED')}, series=[],
        note='Giữ quyết định v5; tọa độ MRC2018 là ứng viên bị loại, không phải trạm khác.'),
    dict(
        entity_id='MYTHUAN', vn_name='Mỹ Thuận', kind='station', branch='Sông Tiền',
        rep='v5:LV3_MY_THUAN__MRC', rep_reason='OWNER_APPROVED trong v5.',
        members={'v5:LV3_MY_THUAN__CAT': dict(link='REJECTED')}, series=[],
        note='Giữ quyết định v5; tọa độ CAT là ứng viên bị loại, không phải trạm khác.'),
    dict(
        entity_id='NMT_MT12', vn_name='Sông Măng Thít — MT12 (Trà Ôn)', kind='station',
        branch='Sông Măng Thít', rep='nmt:MT12',
        rep_reason='Tọa độ duy nhất của mã điểm lấy mẫu MT12 trong SIWRP stations.csv (APPROXIMATE_DATUM_UNSTATED).',
        members={}, series=[], source_allows_anchor=False,
        anchor_block_reason='stations.csv ghi main_river_anchor_eligible=false (sông Măng Thít ngoài trục sông Tiền chính)',
        note='Mã MT12, xã Trà Ôn. Tách khỏi MT13 vì là hai mã điểm lấy mẫu độc lập trong tài liệu gốc.'),
    dict(
        entity_id='NMT_MT13', vn_name='Sông Măng Thít — MT13 (Quới An)', kind='station',
        branch='Sông Măng Thít', rep='nmt:MT13',
        rep_reason='Tọa độ duy nhất của mã điểm lấy mẫu MT13 trong SIWRP stations.csv (APPROXIMATE_DATUM_UNSTATED).',
        members={}, series=[], source_allows_anchor=False,
        anchor_block_reason='stations.csv ghi main_river_anchor_eligible=false (sông Măng Thít ngoài trục sông Tiền chính)',
        note='Mã MT13, xã Quới An.'),
    dict(
        entity_id='SONDOC', vn_name='Sơn Đốc', kind='station', branch='Hàm Luông',
        rep='gfz:SON_DOC',
        rep_reason='Metadata GFZ đi kèm trực tiếp chuỗi quan trắc GFZ; dùng làm đại diện cho chuỗi GFZ.',
        members={
            'zen23497554:Sơn Đốc': dict(link='AUTO'),
            'v5:LV3_SON_DOC__ZEN': dict(link='UNVERIFIED_CANDIDATE', reason=(
                'Tọa độ Zenodo Mekong_Station_Metadata (ODM) cách đại diện ~6,1 km: ứng viên chưa xác minh, giữ '
                'cạnh đại diện, KHÔNG tạo thực thể thứ hai; cần kiểm tra khả năng sai tọa độ/quy ước định vị '
                '(band 5-10 km). Bằng chứng chainage xem geometry.')),
        },
        series=['xman_vl:Sơn Đốc'], note='Một thực thể nghiên cứu Sơn Đốc.'),
    dict(
        entity_id='MYHOA', vn_name='Mỹ Hóa', kind='station', branch='Hàm Luông',
        rep='v5:LV3_MY_HOA__MRC',
        rep_reason=('Trạm MRC "My Hoa" 980503: danh mục trạm chính thức, độ bất định 300 m (nhỏ nhất trong nhóm), '
                    'cách Zenodo 174 m. Chất lượng giữ nguyên PENDING (không nâng VERIFIED).'),
        members={
            'zen23497554:Mỹ Hóa': dict(link='AUTO'),
            'v5:LV3_MY_HOA__ZEN': dict(link='AUTO'),
            'v5:LV3_MY_HOA__CAT': dict(link='REJECTED'),
        },
        series=['xman_vl:Mỹ Hóa', 'siwrr_app:Mỹ Hóa'],
        note=('v5 ghi MRC bắt vào nhánh GRIT nhỏ không tên (có thể sông Bến Tre) còn Zenodo bắt vào Hàm Luông: '
              'rủi ro snap nhánh song song, cần kiểm nhánh trước khi dùng làm neo Hàm Luông.')),
    dict(
        entity_id='HOADINH', vn_name='Hòa Định', kind='station', branch='Sông Tiền', branch_note='Mỹ Tho River theo GRIT',
        rep='v5:LV3_HOA_DINH__IOT',
        rep_reason='Ứng viên duy nhất không bị loại; nằm trên sông (GRIT 0,52 km), km mạng 35,9 khớp nhãn 35-36 km.',
        members={
            'v5:LV3_HOA_DINH__IOT_CODE': dict(link='CONFIRMED_MATCH', reason=(
                'Hai bản giải mã cùng một plus code IoT, cách nhau ~5,6 m: cùng một điểm (mã gốc hỏng, mã sửa ứng viên).')),
            'v5:LV3_HOA_DINH__CAT': dict(link='REJECTED'),
        },
        series=['siwrr_app:Hòa Định'],
        note=('v5 chưa chứng minh trạm IoT Hòa Định cùng điểm đo với bến đò Hòa Định (bản tin); chainage hỗ trợ '
              '(IoT 35,9 km vs nhãn 35-36) nên liên kết chuỗi theo tên ở mức PROBABLE ở lớp nghiên cứu. Tọa độ CAT '
              'bị REJECTED, không phải trạm khác.')),
    dict(
        entity_id='CUARACHBAODINH', vn_name='Cửa rạch Bảo Định', kind='station', branch='Sông Tiền', branch_note='Mỹ Tho River theo GRIT',
        rep='v5:LV3_CUA_RACH_BAO_DINH__LACHONG',
        rep_reason='Ứng viên duy nhất không bị loại; km mạng 46,0 khớp nhãn 47 km. Tọa độ gốc là của trạm Công viên Lạc Hồng.',
        members={'v5:LV3_CUA_RACH_BAO_DINH__GATE': dict(link='REJECTED')},
        series=[], gate_link='GATE_TG_002',
        note=('Ba đối tượng khác nhau: (1) điểm quan trắc tại cửa rạch (thực thể này), (2) Công viên Lạc Hồng/Thủ Khoa '
              'Huân (cùng tọa độ catalog; v5: giả thuyết bí danh chưa chứng minh -> UNRESOLVED_IDENTITY, không tạo neo '
              'thứ hai), (3) công trình cống Bảo Định GATE_TG_002 (đối tượng công trình, liên kết cống-sông PENDING). '
              'Tọa độ cống Bảo Định bị REJECTED làm vị trí trạm cửa rạch, không thành trạm mới.'),
        related_identity=[('CONG_VIEN_LAC_HONG', 'UNRESOLVED_IDENTITY'), ('CONG_VIEN_THU_KHOA_HUAN', 'UNRESOLVED_IDENTITY')]),
    dict(
        entity_id='BINHDAI', vn_name='Bình Đại', kind='station', branch='Cửa Đại',
        rep='v5:LV3_BINH_DAI__MASTER',
        rep_reason=('Tọa độ trùng tuyệt đối giữa v5 MASTER (luận án, bảng 5.1) và Zenodo 23497554 (SRHMC station forms): '
                    'hai nguồn độc lập đồng thuận.'),
        members={
            'zen23497554:Bình Đại': dict(link='CONFIRMED_MATCH', reason='Trùng tuyệt đối (0,000 km) với đại diện.'),
            'v5:LV3_BINH_DAI__ZEN': dict(link='AUTO'),
        },
        series=['xman_vl:Bình Đại'],
        note=('Hai tọa độ khác nhau chỉ là hai location candidates; chưa có tài liệu xác nhận hai vị trí lấy mẫu '
              'thực tế nên KHÔNG ghi là hai sampling locations.')),
    dict(
        entity_id='HUONGMY', vn_name='Hương Mỹ', kind='station', branch='Cổ Chiên',
        rep='zen23497554:Hương Mỹ',
        rep_reason='Zenodo 23497554 lấy từ SRHMC station forms (không ghi approximate), xếp trên Mekong_Station_Metadata.',
        members={'v5:LV3_HUONG_MY__ZEN': dict(link='AUTO')},
        series=['xman_vl:Hương Mỹ'], note=''),
    dict(
        entity_id='ANHIEP', vn_name='An Hiệp', kind='station', branch='Hàm Luông',
        rep='v5:LV3_AN_HIEP__CAT',
        rep_reason='Cả hai ứng viên đều cấp xã/mốc địa danh; chọn bản có review v5 và đo GRIT (cách Hàm Luông 0,40 km).',
        members={'zen23497554:An Hiệp': dict(link='AUTO')},
        series=['xman_vl:An Hiệp'],
        note=('Cả hai ứng viên là mức xã/mốc địa danh (v5 quyết định 6: không định vị được điểm đo); ở quy mô sông '
              'hàng chục km, độ lệch 1,39 km và chainage mạng lệch 0,78 km được chấp nhận ở lớp nghiên cứu, gắn nhãn '
              'APPROXIMATE, không phải điểm đo.')),
    dict(
        entity_id='CHOLACH', vn_name='Chợ Lách', kind='station', branch='Sông Tiền', branch_note='gần cửa Hàm Luông; nhãn nguồn mâu thuẫn Tiền/Hàm Luông, GRIT: Mỹ Tho River',
        rep='v5:LV3_TRAM_CHO_LACH__MRC',
        rep_reason='Trạm MRC "Cho Lach" 980505, bất định 300 m; gần sông hơn mốc thị trấn của catalog (bị REJECTED).',
        members={
            'zen23497554:Chợ Lách': dict(link='AUTO'),
            'v5:LV3_TRAM_CHO_LACH__CAT': dict(link='REJECTED'),
        },
        series=[],
        note=('Sửa định danh: slug cũ "tramcholachtrensongtien...fa555db5d028" -> CHOLACH. Nhãn nhánh khác nhau giữa '
              'nguồn (tên trạm: sông Tiền; catalog/Zenodo: Hàm Luông) nhưng cùng khu vực rẽ nhánh.')),
    dict(
        entity_id='VAMMON_GROUP', vn_name='Vàm Mơn (nhóm ứng viên chưa xác minh)', kind='station', branch='Hàm Luông',
        rep=None, rep_reason='Chưa đủ bằng chứng chọn tọa độ chính.',
        members={
            'v5:LV3_VAM_MON__CAT': dict(link='UNVERIFIED_CANDIDATE', reason='Mốc địa danh (catalog), cách Hàm Luông 1,13 km.'),
            'zen23497554:Vàm Mơn': dict(link='UNVERIFIED_CANDIDATE', reason='Zenodo: bản đồ dự báo được geo-reference.'),
        },
        series=['xman_vl:Vàm Mơn'], identity_status='UNRESOLVED_IDENTITY',
        note='Một nhóm thực thể, hai location candidates chưa xác minh; không phải hai trạm; không tính neo.'),
    dict(
        entity_id='DAINGAI_GROUP', vn_name='Đại Ngãi (nhóm ứng viên chưa xác minh)', kind='station', branch='Sông Hậu',
        rep=None, rep_reason='Chưa đủ bằng chứng chọn tọa độ chính.',
        members={
            'v5:LV3_DAI_NGAI__ZEN': dict(link='UNVERIFIED_CANDIDATE', reason=(
                'Tọa độ gắn với chuỗi mặn ODM/NCHMF; km mạng 27,4 so với nhãn 30.')),
            'v5:LV3_DAI_NGAI__MRC': dict(link='UNVERIFIED_CANDIDATE', reason=(
                'Trạm mực nước MRC 039812 (khác loại thiết bị so với chuỗi mặn); v5 suy luận có thể là hai trạm '
                'khác nhau (thủy văn vs mặn), chưa chứng minh.')),
        },
        series=['siwrr_app:Đại Ngãi'], identity_status='UNRESOLVED_IDENTITY',
        note='Một nhóm thực thể, không tự tạo hai canonical station; không tính neo.'),
]

# Series (no coordinates) are linked by name+branch only and never create a station or an anchor.

# Explicit relations between entities (evidence required for DIFFERENT_ENTITIES).
RELATIONS = [
        dict(entity_a='NMT_MT12', entity_b='NMT_MT13', relation='DIFFERENT_ENTITIES',
             evidence=('Hai mã điểm lấy mẫu độc lập MT12 (Trà Ôn) và MT13 (Quới An) trong stations.csv SIWRP; '
                       'cách nhau ~35,2 km; đây là căn cứ tài liệu, không phải khoảng cách.')),
        dict(entity_a='CUARACHBAODINH', entity_b='GATE_TG_002', relation='DIFFERENT_ENTITIES',
             evidence=('Trạm quan trắc tại cửa rạch (station) khác công trình cống Bảo Định (gate). Tọa độ cống đã '
                       'bị REJECTED làm vị trí trạm; cống giữ ở Canonical Gate Mapping, liên kết cống-sông PENDING.')),
        dict(entity_a='CUARACHBAODINH', entity_b='CONG_VIEN_LAC_HONG', relation='UNRESOLVED_IDENTITY',
             evidence=('Cùng tọa độ catalog; v5: giả thuyết bí danh chỉ có 2 ngày trùng giá trị, chưa chứng minh. '
                       'Không tạo neo thứ hai.')),
        dict(entity_a='CUARACHBAODINH', entity_b='CONG_VIEN_THU_KHOA_HUAN', relation='UNRESOLVED_IDENTITY',
             evidence='Cùng tọa độ catalog; chưa chứng minh bí danh.'),
        dict(entity_a='MYTHO', entity_b='ODM_MY_THO_series', relation='UNRESOLVED_IDENTITY',
             evidence=('Chuỗi ODM giữ riêng theo quyết định v5; chưa khẳng định trạm vật lý độc lập; không áp tọa độ MRC; '
                       'không tạo thêm neo.')),
    ]

# River-branch label conflicts kept in observation metadata (not resolved, not hidden).
BRANCH_CONFLICTS = {
    'MYHOA': 'MRC "My Hoa" bắt vào nhánh GRIT nhỏ không tên (có thể sông Bến Tre) còn Zenodo bắt vào Hàm Luông; kiểm tra hình học: cùng outlet, chainage lệch <3 km nhưng nhãn nhánh chưa xác nhận.',
    'CHOLACH': 'Tên trạm ghi sông Tiền; catalog/Zenodo ghi Hàm Luông; GRIT: Mỹ Tho River (sông Tiền) gần chỗ rẽ nhánh. Nhãn nhánh mâu thuẫn giữa nguồn.',
    'HOADINH': 'Ứng viên CAT (REJECTED) gắn Cửa Tiểu River, ứng viên IoT gắn Mỹ Tho River; IoT chainage mạng 35,9 km khớp nhãn 35-36 km. Nhánh giữa hai nguồn mâu thuẫn.',
}
for _e in ENTITIES:
    if _e['entity_id'] in BRANCH_CONFLICTS:
        _e['branch_conflict'] = BRANCH_CONFLICTS[_e['entity_id']]

