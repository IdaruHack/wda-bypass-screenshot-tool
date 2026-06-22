"""用 comtypes 权威验证 D3D11 CopyResource 的 vtable 偏移。
comtypes 1.4 正确格式：STDMETHOD(restype, "name", [argtypes])"""
import ctypes
import comtypes
from comtypes import GUID, STDMETHOD
import capture_core as cc


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", ctypes.c_void_p), ("RowPitch", ctypes.c_uint), ("DepthPitch", ctypes.c_uint)]


def _ph(name):
    return STDMETHOD(None, name, [])


class ID3D11DeviceContext(comtypes.IUnknown):
    _iid_ = GUID("{c0bfa96c-e083-44b6-8cfd-0755c830d3e2}")
    _methods_ = [
        # ID3D11DeviceChild (vtable 3-6)
        _ph("GetDevice"), _ph("GetPrivateData"), _ph("SetPrivateData"), _ph("SetPrivateDataInterface"),
        # ID3D11DeviceContext (vtable 7+)
        _ph("VSSetConstantBuffers"),      # 7
        _ph("PSSetShaderResources"),      # 8
        _ph("PSSetShader"),               # 9
        _ph("PSSetSamplers"),             # 10
        _ph("VSSetShader"),               # 11
        _ph("DrawIndexed"),               # 12
        _ph("Draw"),                      # 13
        STDMETHOD(ctypes.c_long, "Map", [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE)]),  # 14
        STDMETHOD(None, "Unmap", [ctypes.c_void_p, ctypes.c_uint]),  # 15
        _ph("PSSetConstantBuffers"),      # 16
        _ph("IASetInputLayout"),          # 17
        _ph("IASetVertexBuffers"),        # 18
        _ph("IASetIndexBuffer"),          # 19
        _ph("DrawIndexedInstanced"),      # 20
        _ph("DrawInstanced"),             # 21
        _ph("GSSetConstantBuffers"),      # 22
        _ph("GSSetShader"),               # 23
        _ph("IASetPrimitiveTopology"),    # 24
        _ph("VSSetShaderResources"),      # 25
        _ph("VSSetSamplers"),             # 26
        _ph("Begin"),                     # 27
        _ph("End"),                       # 28
        _ph("SetPredication"),            # 29
        _ph("GSSetShaderResources"),      # 30
        _ph("GSSetSamplers"),             # 31
        _ph("OMSetRenderTargets"),        # 32
        _ph("OMSetRenderTargetsAndUnorderedAccessViews"),  # 33
        _ph("OMSetBlendState"),           # 34
        _ph("OMSetDepthStencilState"),    # 35
        _ph("SOSetTargets"),              # 36
        _ph("DrawAuto"),                  # 37
        _ph("DrawIndexedInstancedIndirect"),  # 38
        _ph("DrawInstancedIndirect"),     # 39
        _ph("Dispatch"),                  # 40
        _ph("DispatchIndirect"),          # 41
        STDMETHOD(None, "RSSetState", [ctypes.c_void_p]),  # 42
        STDMETHOD(None, "RSSetViewports", [ctypes.c_uint, ctypes.c_void_p]),  # 43
        STDMETHOD(None, "RSSetScissorRects", [ctypes.c_uint, ctypes.c_void_p]),  # 44
        STDMETHOD(None, "CopySubresourceRegion", [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]),  # 45
        STDMETHOD(None, "CopyResource", [ctypes.c_void_p, ctypes.c_void_p]),  # 46
        STDMETHOD(None, "UpdateSubresource", [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]),  # 47
        STDMETHOD(None, "CopyStructureCount", [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]),  # 48
    ]


def main():
    device_ptr, context_ptr = cc._create_device()
    print(f"device={hex(device_ptr)}  context={hex(context_ptr)}")
    # comtypes 接口指针：直接用 POINTER 类型构造
    ctx = ctypes.cast(ctypes.c_void_p(context_ptr), ctypes.POINTER(ID3D11DeviceContext))

    class D3D11_SUBRESOURCE_DATA(ctypes.Structure):
        _fields_ = [("pSysMem", ctypes.c_void_p), ("SysMemPitch", ctypes.c_uint), ("SysMemSlicePitch", ctypes.c_uint)]

    W, H = 64, 64
    pixel_data = (b"\x00\x00\xff\xff") * (W * H)
    buf = (ctypes.c_ubyte * len(pixel_data)).from_buffer_copy(pixel_data)

    desc = cc.D3D11_TEXTURE2D_DESC()
    desc.Width = W; desc.Height = H; desc.MipLevels = 1; desc.ArraySize = 1
    desc.Format = 87; desc.SampleDesc = cc.DXGI_SAMPLE_DESC(1, 0)
    desc.Usage = 0; desc.BindFlags = 0x8; desc.CPUAccessFlags = 0; desc.MiscFlags = 0
    init_data = D3D11_SUBRESOURCE_DATA()
    init_data.pSysMem = ctypes.cast(buf, ctypes.c_void_p)
    init_data.SysMemPitch = W * 4

    src_tex = ctypes.c_void_p()
    cc.com_call(device_ptr, 5, ctypes.c_long,
        [ctypes.POINTER(cc.D3D11_TEXTURE2D_DESC), ctypes.POINTER(D3D11_SUBRESOURCE_DATA), ctypes.POINTER(ctypes.c_void_p)],
        ctypes.byref(desc), ctypes.byref(init_data), ctypes.byref(src_tex))
    print(f"src_tex = {hex(src_tex.value)}")

    sdesc = cc.D3D11_TEXTURE2D_DESC()
    sdesc.Width = W; sdesc.Height = H; sdesc.MipLevels = 1; sdesc.ArraySize = 1
    sdesc.Format = 87; sdesc.SampleDesc = cc.DXGI_SAMPLE_DESC(1, 0)
    sdesc.Usage = 3; sdesc.BindFlags = 0; sdesc.CPUAccessFlags = 0x20000; sdesc.MiscFlags = 0
    stg_tex = ctypes.c_void_p()
    cc.com_call(device_ptr, 5, ctypes.c_long,
        [ctypes.POINTER(cc.D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
        ctypes.byref(sdesc), None, ctypes.byref(stg_tex))
    print(f"stg_tex = {hex(stg_tex.value)}")

    # 先用 comtypes 测 Map，确认接口定义/vtable 偏移正确
    print("测试 comtypes Map (确认接口正确)...")
    mapped0 = D3D11_MAPPED_SUBRESOURCE()
    try:
        hr0 = ctx.Map(stg_tex.value, 0, 1, 0, ctypes.byref(mapped0))
        print(f"  Map hr={hex(hr0 & 0xffffffff)} RowPitch={mapped0.RowPitch}")
        if hr0 == 0:
            ctx.Unmap(stg_tex.value, 0)
            print("  comtypes Map 成功 -> 接口定义正确，vtable 偏移正确")
    except Exception as e:
        print(f"  Map 失败: {e}")

    # 检查 src_tex 和 stg_tex 的 desc
    sdesc_chk = cc.D3D11_TEXTURE2D_DESC()
    cc.com_call(src_tex.value, 10, None, [ctypes.POINTER(cc.D3D11_TEXTURE2D_DESC)], ctypes.byref(sdesc_chk))
    print(f"src desc: {sdesc_chk.Width}x{sdesc_chk.Height} fmt={sdesc_chk.Format} usage={sdesc_chk.Usage} bind=0x{sdesc_chk.BindFlags:x}")
    tdesc_chk = cc.D3D11_TEXTURE2D_DESC()
    cc.com_call(stg_tex.value, 10, None, [ctypes.POINTER(cc.D3D11_TEXTURE2D_DESC)], ctypes.byref(tdesc_chk))
    print(f"stg desc: {tdesc_chk.Width}x{tdesc_chk.Height} fmt={tdesc_chk.Format} usage={tdesc_chk.Usage} cpu=0x{tdesc_chk.CPUAccessFlags:x}")

    # 尝试 STAGING -> STAGING 的 CopyResource
    print("\n尝试 STAGING->STAGING CopyResource...")
    stg2 = ctypes.c_void_p()
    cc.com_call(device_ptr, 5, ctypes.c_long,
        [ctypes.POINTER(cc.D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
        ctypes.byref(sdesc), None, ctypes.byref(stg2))
    print(f"stg2 = {hex(stg2.value)}")
    try:
        ctx.CopyResource(stg2.value, stg_tex.value)
        print("  STAGING->STAGING 成功!")
    except Exception as e:
        print(f"  失败: {e}")

    # 先测试安全的 vtable 方法，精确定位偏移
    print("\n=== vtable 偏移验证 ===")
    for name, call in [
        ("RSSetState(42)", lambda: ctx.RSSetState(None)),
        ("RSSetViewports(43)", lambda: ctx.RSSetViewports(0, None)),
        ("RSSetScissorRects(44)", lambda: ctx.RSSetScissorRects(0, None)),
    ]:
        try:
            call()
            print(f"  {name} 成功")
        except Exception as e:
            print(f"  {name} 失败: {e}")

    print("\n调用 ctx.CopyResource (default->staging) ...")
    try:
        ctx.CopyResource(stg_tex.value, src_tex.value)
        print("  成功!")
    except Exception as e:
        print(f"  CopyResource 失败: {e}")

    # 尝试 CopySubresourceRegion (整个资源，pSrcBox=NULL)
    print("\n调用 ctx.CopySubresourceRegion (pSrcBox=NULL) ...")
    try:
        ctx.CopySubresourceRegion(stg_tex.value, 0, 0, 0, 0, src_tex.value, 0, None)
        print("  CopySubresourceRegion 成功!")
        mapped = D3D11_MAPPED_SUBRESOURCE()
        hr = ctx.Map(stg_tex.value, 0, 1, 0, ctypes.byref(mapped))
        print(f"  Map hr={hex(hr & 0xffffffff)} RowPitch={mapped.RowPitch}")
        if hr == 0:
            data = ctypes.string_at(mapped.pData, mapped.RowPitch * H)
            ctx.Unmap(stg_tex.value, 0)
            print(f"  前4字节: {data[:4].hex()} (期望 0000ffff)")
            print(f"  数据正确: {data[:4].hex() == '0000ffff'}")
    except Exception as e:
        print(f"  CopySubresourceRegion 失败: {e}")


if __name__ == "__main__":
    main()
